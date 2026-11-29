from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from ankiloom import cli
from ankiloom.anki.client import AnkiConnectClient
from ankiloom.config import load_config
from ankiloom.config_manager import ConfigManager
from tests.helpers.mdict_fixture import write_synthetic_mdx

runner = CliRunner()


@pytest.mark.asyncio
async def test_yaml_double_quotes_and_off_roundtrip_validation(tmp_path: Path) -> None:
    """Ensure ConfigManager writes double-quoted strings and load_config parses 'off' as str (not bool)."""
    cfg_path = tmp_path / "config.local.yaml"
    cfg_path.write_text(
        """# Keep comment
version: "1.6"
dictionaries:
  en:
    sources:
      - id: "demo_l2"
        label: "Demo L2"
        enabled: true
        tier: "L2_CSS"
        trigger_mode: "always"
        raw_sqlite_path: "./data/dicts/demo_l2.sqlite"
        parser_version: "1.0.0"
        selectors:
          ipa: ".ipa"
anki:
  delivery_mode: "hybrid"
  mappings:
    en:
      deck: "AnkiLoom::EN"
      note_type: "AnkiLoom_Basic"
      dedup_field: "Word"
      dedup_mode: "strict"
""",
        encoding="utf-8",
    )

    cfg = load_config(cfg_path)
    mgr = ConfigManager(cfg_path, read_path=cfg_path)
    sanitized = mgr.get_sanitized_config(cfg)
    sanitized["dictionaries"]["en"]["sources"][0]["module_modes"] = {
        "ipa": "off",
        "word_audio": "on_demand",
        "definition": "always",
        "examples": "always",
    }
    sanitized["dictionaries"]["en"]["sources"][0]["field_transforms"] = {
        "ipa": {
            "multi_match": "split",
            "join_with": " ",
            "inherit_previous": True,
            "exclude_selectors": [],
            "regex_rules": [{"pattern": "^(?!/)(.+?)(?<!/)$", "replace": "/\\1/"}],
        }
    }

    await mgr.save_structured_update(
        {
            "dictionaries": sanitized["dictionaries"],
            "anki": {"mappings": {"en": {"dedup_mode": "off"}}},
        },
        current_config=cfg,
    )

    dumped = cfg_path.read_text(encoding="utf-8")
    assert "# Keep comment" in dumped
    assert 'ipa: "off"' in dumped
    assert 'dedup_mode: "off"' in dumped
    assert 'multi_match: "split"' in dumped
    # Non-L3 defaults must not bloat L2_CSS config blocks
    assert "fallback_when:" not in dumped
    assert "regex_preserve_audio:" not in dumped

    reloaded = load_config(cfg_path)
    assert reloaded.dictionaries["en"].sources[0].module_modes["ipa"] == "off"
    assert reloaded.anki.mappings["en"].dedup_mode == "off"


def test_load_config_yaml_1_2_handles_handwritten_unquoted_off(tmp_path: Path) -> None:
    """Even if a user hand-edits `ipa: off` without quotes, YAML 1.2 loader must not coerce it to bool."""
    cfg_path = tmp_path / "handwritten.yaml"
    cfg_path.write_text(
        """version: "1.6"
dictionaries:
  en:
    sources:
      - id: "d1"
        tier: "L2_CSS"
        raw_sqlite_path: "./d1.sqlite"
        module_modes:
          ipa: off
          word_audio: on_demand
anki:
  mappings:
    en:
      deck: "AnkiLoom::EN"
      note_type: "AnkiLoom_Basic"
      dedup_mode: off
""",
        encoding="utf-8",
    )
    cfg = load_config(cfg_path)
    assert cfg.dictionaries["en"].sources[0].module_modes["ipa"] == "off"
    assert cfg.anki.mappings["en"].dedup_mode == "off"


def test_setup_quotes_generated_fields_and_avoids_numeric_only_dict_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    dict_root = tmp_path / "MyDicts"
    en_root = dict_root / "en"
    en_root.mkdir(parents=True)
    # Chinese filename with edition number only in ASCII -> must NOT become id="9"
    write_synthetic_mdx(
        en_root / "双解词典(第9版).mdx",
        [("apple", '<div class="entry"><span class="def">a fruit</span></div>')],
        title="双解词典(第9版)",
    )

    cfg_path = tmp_path / "config.local.yaml"
    res = runner.invoke(cli.app, ["setup", str(dict_root), "--config", str(cfg_path)])
    assert res.exit_code == 0, res.output
    assert "no need to re-run `adapt`" in res.output

    saved = cfg_path.read_text(encoding="utf-8")
    assert 'id: "en_9"' in saved
    assert 'tier: "L2_CSS"' in saved
    assert 'trigger_mode: "on_demand"' in saved
    assert 'parser_version: "1.0.0"' in saved

    cfg = load_config(cfg_path)
    en_sources = cfg.dictionaries.sources_for_lang("en", enabled_only=False)
    assert len(en_sources) == 1
    assert en_sources[0].id == "en_9"


def test_setup_demo_builds_and_mounts_bilingual_dicts_idempotently(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    cfg_path = tmp_path / "config.local.yaml"

    # Missing both dict_dir and --demo should fail cleanly with helpful hint
    res_missing = runner.invoke(cli.app, ["setup", "--config", str(cfg_path)])
    assert res_missing.exit_code != 0
    assert "--demo" in res_missing.output

    res1 = runner.invoke(cli.app, ["setup", "--demo", "--config", str(cfg_path)])
    assert res1.exit_code == 0, res1.output
    assert "demo_en" in res1.output
    assert "demo_ja" in res1.output
    assert "catalyst" in res1.output
    assert "調和" in res1.output
    assert "newly_mounted=2" in res1.output

    saved = cfg_path.read_text(encoding="utf-8")
    assert 'id: "demo_en"' in saved
    assert 'id: "demo_ja"' in saved
    assert 'tier: "L1_JSON"' in saved

    cfg = load_config(cfg_path)
    assert cfg.dictionaries.get_source("demo_en", lang="en") is not None
    assert cfg.dictionaries.get_source("demo_ja", lang="ja") is not None
    assert cfg.dictionaries["en"].field_priority.definition == ["demo_en"]
    assert cfg.dictionaries["ja"].field_priority.definition == ["demo_ja"]

    # Verify check works end-to-end on documented demo headwords
    res_en = runner.invoke(
        cli.app,
        ["check", "demo_en", "ephemeral", "serendipity", "--config", str(cfg_path), "--json"],
    )
    assert res_en.exit_code == 0, res_en.output
    payload_en = json.loads(res_en.output)
    assert len(payload_en["results"]) == 2
    assert all(r["found"] for r in payload_en["results"])
    assert payload_en["results"][0]["pronunciations"]
    assert payload_en["results"][0]["definition_items"][0]["pos"] == "adj."
    assert payload_en["results"][0]["examples"]

    res_ja = runner.invoke(
        cli.app,
        ["check", "demo_ja", "刹那", "あいまい", "--config", str(cfg_path), "--json"],
    )
    assert res_ja.exit_code == 0, res_ja.output
    payload_ja = json.loads(res_ja.output)
    assert payload_ja["results"][0]["found"] is True
    assert payload_ja["results"][0]["pronunciations"]
    # Alias lookup ('あいまい' -> '曖昧') hits cleanly
    assert payload_ja["results"][1]["found"] is True
    assert payload_ja["results"][1]["resolved_key"] == "曖昧"

    # Second run is strictly idempotent
    res2 = runner.invoke(cli.app, ["setup", "--demo", "--config", str(cfg_path)])
    assert res2.exit_code == 0, res2.output
    assert "newly_mounted=0" in res2.output
    assert "already_mounted=2" in res2.output


def test_anki_schema_default_lang_no_save_and_mismatch_warning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg_path = tmp_path / "config.local.yaml"
    schema_dir = tmp_path / "anki_schema"
    cfg_path.write_text(
        f"""version: "1.6"
storage:
  anki_schema_cache_dir: "{schema_dir.as_posix()}"
runtime:
  default_lang: "en"
anki:
  delivery_mode: "hybrid"
  mappings:
    en:
      deck: "MyDeck"
      note_type: "MyVocab"
      dedup_field: "Word"
""",
        encoding="utf-8",
    )

    class _MockAnki(AnkiConnectClient):
        async def model_names(self) -> list[str]:
            return ["AnkiLoom_Basic", "MyVocab", "OtherVocab"]

        async def model_names_and_ids(self) -> dict[str, int]:
            return {"MyVocab": 1700000001, "OtherVocab": 1700000002}

        async def model_field_names(self, model_name: str) -> list[str]:
            return ["Word", "Meaning"]

        async def model_templates(self, model_name: str) -> dict[str, dict[str, str]]:
            return {"Card 1": {"Front": "{{Word}}", "Back": "{{Meaning}}"}}

        async def model_styling(self, model_name: str) -> str:
            return ".card { font-size: 18px; }"

    monkeypatch.setattr(cli, "_create_anki_client", lambda anki_cfg: _MockAnki(anki_cfg))

    # 1. --no-save exports schema without touching config.local.yaml
    before_bytes = cfg_path.read_bytes()
    res_nosave = runner.invoke(
        cli.app,
        ["anki-schema", "--model", "OtherVocab", "--no-save", "--config", str(cfg_path)],
    )
    assert res_nosave.exit_code == 0, res_nosave.output
    assert (schema_dir / "OtherVocab.json").is_file()
    assert cfg_path.read_bytes() == before_bytes
    assert "--no-save" in res_nosave.output

    # 2. Explicit --model differing from mapping.note_type prints warning & writes double-quoted schema_file
    res_mismatch = runner.invoke(
        cli.app,
        ["anki-schema", "--model", "OtherVocab", "--config", str(cfg_path)],
    )
    assert res_mismatch.exit_code == 0, res_mismatch.output
    assert "differs from configured" in res_mismatch.output
    assert f'schema_file: "{(schema_dir / "OtherVocab.json").as_posix()}"' in cfg_path.read_text(
        encoding="utf-8"
    )

    # 3. Omitting --lang uses runtime.default_lang and mapping.note_type
    res_default = runner.invoke(cli.app, ["anki-schema", "--config", str(cfg_path)])
    assert res_default.exit_code == 0, res_default.output
    assert "Resolved Note Type: 'MyVocab' (lang='en'" in res_default.output
    assert (schema_dir / "MyVocab.json").is_file()
    reloaded = load_config(cfg_path)
    assert reloaded.anki.mappings["en"].schema_file == (schema_dir / "MyVocab.json").as_posix()


def test_reloom_filter_skips_blank_field_templates_and_doctor_warns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from ankiloom.anki.mapper import AnkiFieldMapper
    from ankiloom.config import AnkiMappingConfig
    from ankiloom.llm.client import LLMClient
    from ankiloom.models import CardProposal, SelectedFields
    import httpx

    mapping = AnkiMappingConfig(
        deck="MyDeck",
        note_type="MyVocab",
        fields={
            "Word": "{{ selected_fields.headword }}",
            "Meaning": "{{ selected_fields.definition }}",
            "lev": "",
            "PrivateBlank": "   ",
        },
        reloom_updatable_fields=["Meaning", "lev"],
    )
    proposal = CardProposal(
        proposal_id="p_blank_guard",
        lang="en",
        selected_fields=SelectedFields(headword="ephemeral", definition="short-lived"),
    )
    mapper = AnkiFieldMapper()
    rendered = mapper.render_fields(proposal, mapping)
    filtered = mapper.filter_reloom_fields(rendered, mapping)
    assert filtered == {"Meaning": "short-lived"}
    assert "lev" not in filtered

    cfg_path = tmp_path / "config.local.yaml"
    cfg_path.write_text(
        f"""version: "1.6"
storage:
  tts_cache_dir: "{(tmp_path / 'tts').as_posix()}"
anki:
  delivery_mode: "apkg"
  mappings:
    en:
      deck: "MyDeck"
      note_type: "MyVocab"
      fields:
        Word: "{{{{ selected_fields.headword }}}}"
        Meaning: "{{{{ selected_fields.definition }}}}"
        lev: ""
        extra_blank: ""
      reloom_updatable_fields:
        - "Meaning"
        - "extra_blank"
""",
        encoding="utf-8",
    )

    def _mock_llm(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"data": [{"id": "qwen2.5:7b"}]})

    monkeypatch.setattr(
        cli,
        "_create_llm_client",
        lambda llm_cfg: LLMClient(
            llm_cfg,
            http_client=httpx.AsyncClient(transport=httpx.MockTransport(_mock_llm)),
        ),
    )

    res = runner.invoke(cli.app, ["doctor", "--config", str(cfg_path), "--json"])
    assert res.exit_code == 0, res.output
    data = json.loads(res.output)
    assert data["status"] == "warn"
    warnings = data.get("mapping_warnings") or []
    assert any("extra_blank" in w and "reloom_updatable_fields" in w for w in warnings)
    assert any("lev" in w and "omitted" in w for w in warnings)

