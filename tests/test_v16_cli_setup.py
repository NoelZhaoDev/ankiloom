from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from typer.testing import CliRunner

from ankiloom import cli
from ankiloom.anki.client import AnkiConnectClient, AnkiOfflineError
from ankiloom.config import AnkiConfig, LLMConfig, load_config
from ankiloom.llm.client import LLMClient
from tests.helpers.mdict_fixture import write_synthetic_mdd, write_synthetic_mdx

runner = CliRunner()


def _create_mock_dict_tree(dict_root: Path) -> None:
    en_dir = dict_root / "en" / "LearnerDict"
    en_dir.mkdir(parents=True)
    write_synthetic_mdx(
        en_dir / "learner_en.mdx",
        [
            (
                "ephemeral",
                '<div class="entry"><span class="ipa">/ɪˈfem.ər.əl/</span>'
                '<a class="aud" href="sound://ephemeral.mp3">Play</a>'
                '<div class="sense"><span class="def">lasting for a very short time</span></div></div>',
            ),
            (
                "serendipity",
                '<div class="entry"><span class="ipa">/ˌser.ənˈdɪp.ə.ti/</span>'
                '<div class="sense"><span class="def">finding good things by chance</span></div></div>',
            ),
        ],
        title="Synthetic Learner EN",
    )
    write_synthetic_mdd(
        en_dir / "learner_en.mdd",
        [("ephemeral.mp3", b"ID3\x03\x00\x00\x00\x00\x00\x00fake-mp3-data")],
    )
    (en_dir / "learner.css").write_text(".entry { font-family: serif; }", encoding="utf-8")

    ja_dir = dict_root / "ja"
    ja_dir.mkdir(parents=True)
    (ja_dir / "ja_core.jsonl").write_text(
        json.dumps(
            {
                "headword": "刹那",
                "lang": "ja",
                "aliases": ["せつな"],
                "pronunciations": [{"text": "せつな [1]", "region": "pitch"}],
                "senses": [{"pos": "名", "definition": "a split second; an instant"}],
            },
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )


def test_setup_idempotent_lang_subdirs_preserves_comments_and_never_writes_template(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("ANKILOOM_DELIVERY_MODE", raising=False)

    template_text = (
        "# Template comment MUST be preserved\n"
        'version: "1.6"\n'
        "storage:\n"
        '  snapshot_export_dir: "./data/snapshots"\n'
        "anki:\n"
        '  delivery_mode: "hybrid"\n'
    )
    template_path = tmp_path / "config.template.yaml"
    template_path.write_text(template_text, encoding="utf-8")
    template_bytes_before = template_path.read_bytes()

    (tmp_path / ".env.example").write_text("# sample env\nENV_LLM_API_KEY=\n", encoding="utf-8")

    dict_root = tmp_path / "MyDicts"
    _create_mock_dict_tree(dict_root)

    # First run: initializes config.local.yaml & .env, indexes both dicts, mounts them, emits AI brief
    res1 = runner.invoke(cli.app, ["setup", str(dict_root)])
    assert res1.exit_code == 0, res1.output
    assert "indexed=2" in res1.output
    assert "newly_mounted=2" in res1.output

    # Template file must NEVER be modified
    assert template_path.read_bytes() == template_bytes_before
    local_cfg_path = tmp_path / "config.local.yaml"
    assert local_cfg_path.is_file()
    assert (tmp_path / ".env").is_file()

    saved_yaml = local_cfg_path.read_text(encoding="utf-8")
    assert "# Template comment MUST be preserved" in saved_yaml

    cfg = load_config(local_cfg_path)
    assert cfg.storage.dict_dir == dict_root.as_posix()

    en_sources = cfg.dictionaries.sources_for_lang("en", enabled_only=False)
    ja_sources = cfg.dictionaries.sources_for_lang("ja", enabled_only=False)
    assert len(en_sources) == 1
    assert en_sources[0].id == "learner_en"
    assert en_sources[0].tier == "L2_CSS"
    assert en_sources[0].trigger_mode == "on_demand"
    assert en_sources[0].selectors == {}
    assert en_sources[0].assets_dir == (dict_root / "en" / "LearnerDict").as_posix()
    assert Path(en_sources[0].raw_sqlite_path).is_file()

    assert len(ja_sources) == 1
    assert ja_sources[0].id == "ja_core"
    assert ja_sources[0].tier == "L1_JSON"
    assert ja_sources[0].trigger_mode == "always"

    # AI adaptation brief auto-generated for MDX dict
    assert (tmp_path / "data" / "ai_brief_learner_en.txt").is_file()

    # Second run: strictly idempotent (skips re-indexing & never duplicates sources)
    res2 = runner.invoke(cli.app, ["setup", str(dict_root)])
    assert res2.exit_code == 0, res2.output
    assert "indexed=0" in res2.output
    assert "skipped_up_to_date=2" in res2.output
    assert "newly_mounted=0" in res2.output
    assert "already_mounted=2" in res2.output

    cfg2 = load_config(local_cfg_path)
    assert len(cfg2.dictionaries.sources_for_lang("en", enabled_only=False)) == 1
    assert len(cfg2.dictionaries.sources_for_lang("ja", enabled_only=False)) == 1
    assert "# Template comment MUST be preserved" in local_cfg_path.read_text(encoding="utf-8")


def test_adapt_and_check_resolve_dict_id_and_auto_sample(tmp_path: Path) -> None:
    dict_root = tmp_path / "Dicts"
    _create_mock_dict_tree(dict_root)
    cfg_path = tmp_path / "config.local.yaml"

    res_setup = runner.invoke(cli.app, ["setup", str(dict_root), "--config", str(cfg_path)])
    assert res_setup.exit_code == 0, res_setup.output

    # 1. `adapt` looks up sqlite/lang/label by dict_id without requiring file paths
    brief_out = tmp_path / "custom_brief.txt"
    res_adapt = runner.invoke(
        cli.app,
        ["adapt", "learner_en", "--config", str(cfg_path), "--out", str(brief_out)],
    )
    assert res_adapt.exit_code == 0, res_adapt.output
    assert brief_out.is_file()
    brief_text = brief_out.read_text(encoding="utf-8")
    assert 'id: "learner_en"' in brief_text
    assert "Synthetic Learner EN" in brief_text

    # 2. `check` without headwords auto-picks representative headwords and runs test-parse
    res_check_auto = runner.invoke(
        cli.app,
        ["check", "learner_en", "--config", str(cfg_path), "--json"],
    )
    assert res_check_auto.exit_code == 0, res_check_auto.output
    payload_auto = json.loads(res_check_auto.output)
    assert payload_auto["dict_id"] == "learner_en"
    assert len(payload_auto["results"]) >= 1
    assert all(item["found"] for item in payload_auto["results"])

    # 3. `check` with explicit headword on L1_JSON source
    res_check_ja = runner.invoke(
        cli.app,
        ["check", "ja_core", "刹那", "--config", str(cfg_path), "--json"],
    )
    assert res_check_ja.exit_code == 0, res_check_ja.output
    payload_ja = json.loads(res_check_ja.output)
    assert payload_ja["dict_id"] == "ja_core"
    assert payload_ja["results"][0]["found"] is True
    assert payload_ja["results"][0]["definitions"]


def test_start_no_build_and_rebuild_paths_with_mocked_uvicorn_and_subprocess(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg_path = tmp_path / "config.local.yaml"
    cfg_path.write_text(
        'version: "1.6"\nruntime:\n  host: "127.0.0.1"\n  port: 8899\nanki:\n  delivery_mode: "apkg"\n',
        encoding="utf-8",
    )

    fake_frontend = tmp_path / "frontend"
    (fake_frontend / "src").mkdir(parents=True)
    (fake_frontend / "node_modules").mkdir(parents=True)
    (fake_frontend / "package.json").write_text('{"name":"test"}', encoding="utf-8")
    (fake_frontend / "src" / "App.tsx").write_text("export default 1", encoding="utf-8")

    subprocess_calls: list[list[str]] = []
    uvicorn_calls: list[tuple[str, int]] = []

    monkeypatch.setattr(cli, "_resolve_frontend_dir", lambda: fake_frontend)
    monkeypatch.setattr(cli, "_detect_lan_ip", lambda: "192.168.1.50")
    monkeypatch.setattr(cli.shutil, "which", lambda name: "/usr/local/bin/npm" if name == "npm" else None)
    monkeypatch.setattr(
        cli,
        "_run_subprocess",
        lambda cmd, cwd=None: subprocess_calls.append(cmd),
    )
    monkeypatch.setattr(
        cli,
        "_run_uvicorn",
        lambda app, host, port: uvicorn_calls.append((host, port)),
    )

    # 1. --no-build skips npm even though dist/index.html is missing
    res_nobuild = runner.invoke(
        cli.app, ["start", "--config", str(cfg_path), "--no-build"]
    )
    assert res_nobuild.exit_code == 0, res_nobuild.output
    assert subprocess_calls == []
    assert uvicorn_calls == [("127.0.0.1", 8899)]
    assert "http://127.0.0.1:8899" in res_nobuild.output
    assert "192.168.1.50:8899" in res_nobuild.output

    # 2. Without --no-build (dist missing): triggers `npm run build` then starts uvicorn
    res_build = runner.invoke(
        cli.app, ["start", "--config", str(cfg_path), "--port", "9001"]
    )
    assert res_build.exit_code == 0, res_build.output
    assert subprocess_calls == [["/usr/local/bin/npm", "run", "build"]]
    assert uvicorn_calls[-1] == ("127.0.0.1", 9001)


def test_doctor_json_with_mocked_anki_and_llm(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("ANKILOOM_DELIVERY_MODE", raising=False)
    cfg_path = tmp_path / "config.local.yaml"
    cfg_path.write_text(
        f"""version: "1.6"
storage:
  tts_cache_dir: "{(tmp_path / 'tts').as_posix()}"
anki:
  delivery_mode: "hybrid"
""",
        encoding="utf-8",
    )

    class _MockOfflineAnki(AnkiConnectClient):
        async def version(self) -> int:
            raise AnkiOfflineError("offline")

    def _mock_llm_handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"data": [{"id": "qwen2.5:7b"}]})

    monkeypatch.setattr(cli, "_create_anki_client", lambda anki_cfg: _MockOfflineAnki(anki_cfg))
    monkeypatch.setattr(
        cli,
        "_create_llm_client",
        lambda llm_cfg: LLMClient(
            llm_cfg,
            http_client=httpx.AsyncClient(transport=httpx.MockTransport(_mock_llm_handler)),
        ),
    )

    res = runner.invoke(cli.app, ["doctor", "--config", str(cfg_path), "--json"])
    assert res.exit_code == 0, res.output
    data = json.loads(res.output)
    assert data["config"]["status"] == "ok"
    assert data["config"]["delivery_mode"] == "hybrid"
    assert data["config"]["delivery_mode_source"] == "yaml"
    assert data["anki"]["effective_channel"] == "apkg"
    assert data["anki"]["status"] == "warn"
    assert data["tts"]["status"] == "ok"
    assert data["llm_providers"][0]["status"] == "ok"
    assert "uv" in data["environment"]


def test_anki_schema_exports_json_and_updates_config_preserving_comments(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg_path = tmp_path / "config.local.yaml"
    schema_dir = tmp_path / "anki_schema"
    cfg_path.write_text(
        f"""# Keep my custom comment
version: "1.6"
storage:
  anki_schema_cache_dir: "{schema_dir.as_posix()}"
anki:
  delivery_mode: "hybrid"
  mappings:
    en:
      deck: "英语"
      note_type: "eng"
      dedup_field: "id"
""",
        encoding="utf-8",
    )

    class _MockEngAnki(AnkiConnectClient):
        async def model_names(self) -> list[str]:
            return ["AnkiLoom_Basic", "eng"]

        async def model_names_and_ids(self) -> dict[str, int]:
            return {"eng": 1700000000123}

        async def model_field_names(self, model_name: str) -> list[str]:
            return ["id", "lemma", "sense"]

        async def model_templates(self, model_name: str) -> dict[str, dict[str, str]]:
            return {"Card 1": {"Front": "{{lemma}}", "Back": "{{FrontSide}}<hr>{{sense}}"}}

        async def model_styling(self, model_name: str) -> str:
            return ".card { font-size: 20px; }"

    monkeypatch.setattr(cli, "_create_anki_client", lambda anki_cfg: _MockEngAnki(anki_cfg))

    res = runner.invoke(cli.app, ["anki-schema", "--lang", "en", "--config", str(cfg_path)])
    assert res.exit_code == 0, res.output

    out_file = schema_dir / "eng.json"
    assert out_file.is_file()
    schema_data = json.loads(out_file.read_text(encoding="utf-8"))
    assert schema_data["model_name"] == "eng"
    assert schema_data["model_id"] == 1700000000123
    assert schema_data["fields"] == ["id", "lemma", "sense"]

    updated_yaml = cfg_path.read_text(encoding="utf-8")
    assert "# Keep my custom comment" in updated_yaml
    reloaded = load_config(cfg_path)
    assert reloaded.anki.mappings["en"].schema_file == out_file.as_posix()
