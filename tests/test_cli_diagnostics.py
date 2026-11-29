from __future__ import annotations

import json
from pathlib import Path

import httpx
from typer.testing import CliRunner

from ankiloom import cli
from ankiloom.anki.client import AnkiConnectClient
from ankiloom.config import AnkiConfig
from tests.helpers.mdict_fixture import write_synthetic_mdd, write_synthetic_mdx
from tests.test_anki_sync import FakeAnkiServer

runner = CliRunner()


def _create_sample_mdx_mdd(tmp_path: Path) -> tuple[Path, Path]:
    mdx_path = write_synthetic_mdx(
        tmp_path / "sample.mdx",
        [
            (
                "record",
                '<div class="entry"><span class="pron">/ˈrek.ɔːd/</span>'
                '<a class="word-audio" href="sound://audio/record_gb.mp3">UK</a>'
                '<div class="sense"><span class="def">n. 纪录；唱片</span>'
                '<div class="example"><span class="en">She broke the world record.</span>'
                '<span class="zh">她打破了世界纪录。</span>'
                '<a class="ex-audio" href="sound://audio/ex_1.mp3">Play</a></div></div></div>',
            ),
            ("records", "@@@LINK=record"),
            ("ephemeral", '<div class="entry"><span class="pron">/ɪˈfem.ər.əl/</span></div>'),
            ("serendipity", '<div class="entry"><span class="pron">/ˌser.ənˈdɪp.ə.ti/</span></div>'),
        ],
        title="Sample Synthetic Dictionary",
    )
    mdd_path = write_synthetic_mdd(
        tmp_path / "sample.mdd",
        [
            ("\\audio\\record_gb.mp3", b"ID3\x03\x00\x00\x00\x00\x00\x00demo-word-mp3"),
            ("\\audio\\ex_1.mp3", b"ID3\x03\x00\x00\x00\x00\x00\x00demo-ex-mp3"),
        ],
    )
    return mdx_path, mdd_path


def test_inspect_dict_mdx_and_sqlite_json(tmp_path: Path) -> None:
    mdx_path, _mdd_path = _create_sample_mdx_mdd(tmp_path)

    # 1. Inspect .mdx + sibling .mdd before indexing
    res_mdx = runner.invoke(cli.app, ["inspect-dict", str(mdx_path), "--json"])
    assert res_mdx.exit_code == 0, res_mdx.output
    data_mdx = json.loads(res_mdx.output)
    assert data_mdx["kind"] == "mdx"
    assert data_mdx["supported"] is True
    assert data_mdx["mdx"]["compression"] == "zlib"
    assert data_mdx["mdx"]["num_entries"] >= 4
    assert len(data_mdx["sibling_mdds"]) == 1
    assert ".mp3" in data_mdx["sibling_mdds"][0]["extension_counts"]

    # 2. Index and inspect resulting Raw SQLite
    sqlite_path = tmp_path / "demo.sqlite"
    res_idx = runner.invoke(cli.app, ["index", str(mdx_path), "--out", str(sqlite_path)])
    assert res_idx.exit_code == 0, res_idx.output

    res_sql = runner.invoke(cli.app, ["inspect-dict", str(sqlite_path), "--json"])
    assert res_sql.exit_code == 0, res_sql.output
    data_sql = json.loads(res_sql.output)
    assert data_sql["kind"] == "raw_sqlite"
    assert data_sql["supported"] is True
    assert data_sql["entry_count"] >= 2
    assert data_sql["media_count"] >= 2
    assert ".mp3" in data_sql["media_extensions"]


def test_index_and_inspect_l1_jsonl(tmp_path: Path) -> None:
    jsonl_path = tmp_path / "standard_mini.jsonl"
    jsonl_path.write_text(
        json.dumps(
            {
                "headword": "eloquent",
                "lang": "en",
                "aliases": ["eloquently"],
                "pronunciations": [{"text": "/ˈel.ə.kwənt/", "region": "UK"}],
                "senses": [
                    {
                        "pos": "adj.",
                        "definition": "fluent or persuasive in speaking or writing",
                    }
                ],
                "tags": ["C1"],
            }
        )
        + "\n",
        encoding="utf-8",
    )

    res_inspect = runner.invoke(cli.app, ["inspect-dict", str(jsonl_path), "--json"])
    assert res_inspect.exit_code == 0, res_inspect.output
    inspect_data = json.loads(res_inspect.output)
    assert inspect_data["kind"] == "l1_jsonl"
    assert inspect_data["supported"] is True
    assert inspect_data["recommended_tier"] == "L1_JSON"
    assert inspect_data["valid_count"] == 1
    assert inspect_data["alias_count"] == 1

    out_sqlite = tmp_path / "standard_mini.sqlite"
    res_idx = runner.invoke(cli.app, ["index", str(jsonl_path), "--out", str(out_sqlite)])
    assert res_idx.exit_code == 0, res_idx.output
    assert out_sqlite.is_file()


def test_test_parse_l2_css_and_diagnostics(tmp_path: Path) -> None:
    mdx_path, _mdd_path = _create_sample_mdx_mdd(tmp_path)
    sqlite_path = tmp_path / "sample.sqlite"
    assert runner.invoke(cli.app, ["index", str(mdx_path), "--out", str(sqlite_path)]).exit_code == 0

    cfg_path = tmp_path / "config.test.yaml"
    cfg_path.write_text(
        f"""
version: "1.2"
dictionaries:
  en:
    sources:
      - id: "sample_en"
        label: "Sample EN"
        enabled: true
        tier: "L2_CSS"
        trigger_mode: "always"
        raw_sqlite_path: "{sqlite_path.as_posix()}"
        selectors:
          ipa: ".pron"
          word_audio: "a.word-audio[href^='sound://']"
          sense_block: ".sense"
          definition: ".def"
          example_block: ".example"
          example_text: ".en"
          example_translation: ".zh"
          example_audio: "a.ex-audio[href^='sound://']"
""",
        encoding="utf-8",
    )

    res = runner.invoke(
        cli.app,
        ["test-parse", "sample_en", "record", "records", "--config", str(cfg_path), "--json"],
    )
    assert res.exit_code == 0, res.output
    payload = json.loads(res.output)
    assert payload["dict_id"] == "sample_en"
    assert len(payload["results"]) == 2

    rec = payload["results"][0]
    assert rec["found"] is True
    assert rec["resolved_key"] == "record"
    assert rec["pronunciations"][0]["value"] == "/ˈrek.ɔːd/"
    assert rec["pronunciations"][0]["mdd_exists"] is True
    assert len(rec["definitions"]) >= 1
    assert len(rec["examples"]) >= 1
    assert rec["examples"][0]["mdd_exists"] is True
    assert rec["diagnostics"] == []

    # Second word followed @@@LINK= redirect
    linked = payload["results"][1]
    assert linked["found"] is True
    assert linked["resolved_key"] == "record"
    assert linked["hops"] == ["records", "record"]


def test_inspect_anki_mocked(monkeypatch, tmp_path: Path) -> None:
    server = FakeAnkiServer(decks=["AnkiLoom::EN", "MyVocab"], models=["MyCustomNote"])
    server.models["MyCustomNote"] = {
        "inOrderFields": ["Expression", "Reading", "Glossary", "PersonalNotes"],
        "templates": {"Recognition": {"Front": "{{Expression}}", "Back": "{{Glossary}}"}},
    }

    def _fake_factory(anki_cfg: AnkiConfig) -> AnkiConnectClient:
        http = httpx.AsyncClient(transport=httpx.MockTransport(server.handler))
        return AnkiConnectClient(anki_cfg, http_client=http)

    monkeypatch.setattr(cli, "_create_anki_client", _fake_factory)

    cfg_path = tmp_path / "cfg.yaml"
    cfg_path.write_text('version: "1.2"\n', encoding="utf-8")

    res = runner.invoke(
        cli.app,
        ["inspect-anki", "--config", str(cfg_path), "--model", "MyCustomNote", "--json"],
    )
    assert res.exit_code == 0, res.output
    data = json.loads(res.output)
    assert data["api_version"] == 6
    assert "MyVocab" in data["decks"]
    assert data["selected_model"]["name"] == "MyCustomNote"
    assert data["selected_model"]["default_dedup_field"] == "Expression"
    assert data["selected_model"]["fields"] == [
        "Expression",
        "Reading",
        "Glossary",
        "PersonalNotes",
    ]
    assert data["selected_model"]["card_templates"] == ["Recognition"]


def test_compact_raw_html_folds_siblings_and_preserves_structure() -> None:
    from ankiloom.dict_engine.html_compact import compact_raw_html

    # Simulate a huge 25-sense entry with inline script, style, and base64 image
    senses = "".join(
        f'<div class="sense"><span class="def">Meaning number {i} ' + ("details " * 15) + "</span>"
        f'<div class="example"><a class="exa" href="sound://exa/ex_{i}.mp3">Play</a>'
        f'<span class="en">Example sentence {i}.</span></div></div>'
        for i in range(1, 26)
    )
    huge_html = (
        '<style>.def{color:red}</style><script>alert(1)</script>'
        '<div class="entry"><span class="pron">/test/</span>'
        '<img src="data:image/png;base64,' + ("A" * 2000) + '"/>'
        '<a class="word-audio" href="sound://hwd/test_uk.mp3">UK</a>'
        + senses
        + "</div>"
    )
    assert len(huge_html) > 8000

    compacted, truncated = compact_raw_html(huge_html, max_chars=3000)
    assert len(compacted) <= 3000
    assert truncated is False
    assert "<script>" not in compacted
    assert "<style>" not in compacted
    assert "A" * 100 not in compacted
    assert "similar <div.sense> siblings omitted" in compacted
    assert 'href="sound://hwd/test_uk.mp3"' in compacted
    assert 'href="sound://exa/ex_1.mp3"' in compacted
    assert 'class="pron"' in compacted


def test_dump_raw_compact_and_ai_brief_cli(tmp_path: Path) -> None:
    mdx_path, _mdd_path = _create_sample_mdx_mdd(tmp_path)
    sqlite_path = tmp_path / "sample.sqlite"
    assert runner.invoke(cli.app, ["index", str(mdx_path), "--out", str(sqlite_path)]).exit_code == 0

    # 1. dump-raw --compact
    dump_out = tmp_path / "record_compact.html"
    res_dump = runner.invoke(
        cli.app,
        ["dump-raw", str(sqlite_path), "record", "--compact", "--max-chars", "2000", "--out", str(dump_out)],
    )
    assert res_dump.exit_code == 0, res_dump.output
    assert dump_out.is_file()
    assert 'href="sound://audio/record_gb.mp3"' in dump_out.read_text(encoding="utf-8")

    # 2. ai-brief auto-sampling & ready-to-paste prompt generation
    brief_out = tmp_path / "ai_brief_sample.txt"
    res_brief = runner.invoke(
        cli.app,
        [
            "ai-brief",
            str(sqlite_path),
            "--id",
            "sample_en",
            "--label",
            "示例词典",
            "--lang",
            "en",
            "--role",
            "always",
            "--out",
            str(brief_out),
        ],
    )
    assert res_brief.exit_code == 0, res_brief.output
    assert brief_out.is_file()
    content = brief_out.read_text(encoding="utf-8")
    assert "1-Shot" in content
    assert 'id: "sample_en"' in content
    assert 'label: "示例词典"' in content
    assert "pos:" in content
    assert "exclude_selectors" in content
    assert "uv run ankiloom check" in content
    assert "uv run ankiloom test-parse" in content
    assert "```html" in content
    assert len(content) < 18000


def test_pick_representative_headwords_prefers_cjk_for_ja(tmp_path: Path) -> None:
    from ankiloom.dict_engine.html_compact import pick_representative_headwords

    mdx_path = write_synthetic_mdx(
        tmp_path / "ja_mini.mdx",
        [
            ("AC", "<div>" + ("x" * 2000) + "</div>"),
            ("WIRED", "<div>" + ("y" * 2000) + "</div>"),
            ("食べる", '<div><a href="sound://t.mp3">Play</a>' + ("説明" * 600) + "</div>"),
            ("静か", '<div><a href="sound://s.mp3">Play</a>' + ("解説" * 900) + "</div>"),
        ],
        title="JA Synthetic Dict",
    )
    sqlite_path = tmp_path / "ja_mini.sqlite"
    assert runner.invoke(cli.app, ["index", str(mdx_path), "--out", str(sqlite_path)]).exit_code == 0

    picked = pick_representative_headwords(sqlite_path, count=2, lang="ja")
    assert set(picked) == {"食べる", "静か"}


def test_check_distinguishes_entry_absent_from_never_matched_and_flags_missing_pos_and_fake_ipa(
    tmp_path: Path,
) -> None:
    mdx_path = write_synthetic_mdx(
        tmp_path / "diag.mdx",
        [
            (
                "decease",
                '<div class="entry"><span class="head"><span class="hwd">decease</span>'
                '<span class="pron">/dɪˈsiːs/</span><span class="pos">noun</span>'
                '<a class="w-aud" href="sound://audio/decease.mp3">UK</a></span>'
                '<div class="sense"><span class="def">death</span>'
                '<div class="ex"><span class="en">On his decease, the estate passed on.</span>'
                '<span class="zh">他去世后，财产移交了。</span></div></div></div>',
            ),
            (
                "bidet",
                '<div class="entry"><span class="head"><span class="hwd">bidet</span>'
                '<span class="pron">/ˈbiːdeɪ/</span><span class="pos">noun</span>'
                '<a class="w-aud" href="sound://audio/bidet.mp3">UK</a></span>'
                '<div class="sense"><span class="def">a low basin for washing</span></div></div>',
            ),
            (
                "test",
                '<div class="entry"><span class="head"><span class="hwd">test</span>'
                '<span class="pron">/test/</span><span class="pos">noun</span>'
                '<a class="w-aud" href="sound://audio/test.mp3">UK</a></span>'
                '<div class="sense"><span class="def">an exam</span>'
                '<div class="ex"><span class="en">Take a test.</span>'
                '<span class="zh">参加考试。</span></div></div></div>',
            ),
        ],
        title="Diagnostic Synthetic Dict",
    )
    write_synthetic_mdd(
        tmp_path / "diag.mdd",
        [
            ("\\audio\\decease.mp3", b"ID3\x03\x00\x00\x00\x00\x00\x00a"),
            ("\\audio\\bidet.mp3", b"ID3\x03\x00\x00\x00\x00\x00\x00b"),
            ("\\audio\\test.mp3", b"ID3\x03\x00\x00\x00\x00\x00\x00c"),
        ],
    )
    sqlite_path = tmp_path / "diag.sqlite"
    assert runner.invoke(cli.app, ["index", str(mdx_path), "--out", str(sqlite_path)]).exit_code == 0

    # Case 1: valid config with pos -> `bidet` lacks examples, classified as entry_absent (zero diagnostics!)
    good_cfg = tmp_path / "good.yaml"
    good_cfg.write_text(
        f"""version: "1.6"
dictionaries:
  en:
    sources:
      - id: "diag_good"
        label: "Diag Good"
        enabled: true
        tier: "L2_CSS"
        trigger_mode: "always"
        raw_sqlite_path: "{sqlite_path.as_posix()}"
        selectors:
          entry_head: ".head"
          ipa: ".pron"
          word_audio: "a.w-aud[href^='sound://']"
          sense_block: ".sense"
          pos: ".pos"
          definition: ".def"
          example_block: ".ex"
          example_text: ".en"
          example_translation: ".zh"
""",
        encoding="utf-8",
    )

    res_both = runner.invoke(
        cli.app, ["check", "diag_good", "decease", "bidet", "--config", str(good_cfg), "--json"]
    )
    assert res_both.exit_code == 0, res_both.output
    data_both = json.loads(res_both.output)
    assert data_both["config_warnings"] == []
    assert data_both["selector_summary"]["example_block"]["status"] == "entry_absent_some"
    assert data_both["results"][0]["diagnostics"] == []
    assert data_both["results"][1]["diagnostics"] == []
    assert len(data_both["results"][1]["absent_in_entry"]) == 1
    assert "example_block" in data_both["results"][1]["absent_in_entry"][0]

    # Even testing ONLY `bidet` triggers corpus probe -> discovers examples in corpus -> entry_absent_all_tested
    res_single = runner.invoke(
        cli.app, ["check", "diag_good", "bidet", "--config", str(good_cfg), "--json"]
    )
    assert res_single.exit_code == 0, res_single.output
    data_single = json.loads(res_single.output)
    assert data_single["selector_summary"]["example_block"]["status"] == "entry_absent_all_tested"
    assert data_single["selector_summary"]["example_block"]["corpus_matched_entries"] >= 1
    assert data_single["results"][0]["diagnostics"] == []

    # Short real IPA `/test/` on `test` must NOT trigger false-positive fake-IPA warning
    res_test_word = runner.invoke(
        cli.app, ["check", "diag_good", "test", "--config", str(good_cfg), "--json"]
    )
    assert res_test_word.exit_code == 0, res_test_word.output
    assert json.loads(res_test_word.output)["results"][0]["diagnostics"] == []

    # Case 2: missing pos, broken example_translation selector, and fake IPA matching `.hwd`
    bad_cfg = tmp_path / "bad.yaml"
    bad_cfg.write_text(
        f"""version: "1.6"
dictionaries:
  en:
    sources:
      - id: "diag_bad"
        label: "Diag Bad"
        enabled: true
        tier: "L2_CSS"
        trigger_mode: "always"
        raw_sqlite_path: "{sqlite_path.as_posix()}"
        selectors:
          entry_head: ".head"
          ipa: ".hwd"
          word_audio: "a.w-aud[href^='sound://']"
          sense_block: ".sense"
          definition: ".def"
          example_block: ".ex"
          example_text: ".en"
          example_translation: ".nonexistent_trans"
""",
        encoding="utf-8",
    )
    res_bad = runner.invoke(
        cli.app, ["check", "diag_bad", "decease", "bidet", "--config", str(bad_cfg), "--json"]
    )
    assert res_bad.exit_code == 0, res_bad.output
    data_bad = json.loads(res_bad.output)
    assert any("Missing 'pos' selector" in w for w in data_bad["config_warnings"])
    assert data_bad["selector_summary"]["example_translation"]["status"] == "never_matched"
    decease_diags = data_bad["results"][0]["diagnostics"]
    assert any("looks identical to headword" in d for d in decease_diags)
    assert any("example_translation" in d and "never matched" in d for d in decease_diags)


