from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
from pydantic import ValidationError
from typer.testing import CliRunner

from ankiloom import cli
from ankiloom.anki.client import AnkiConnectClient
from ankiloom.api.app import create_app
from ankiloom.config import (
    AppConfig,
    DictionariesConfig,
    DictionarySourceConfig,
    FieldPriorityConfig,
    LanguageDictionariesConfig,
    StorageConfig,
    load_config,
)
from ankiloom.db.cache_repo import DictCacheRepo
from ankiloom.dict_engine.aggregator import DictionaryAggregator
from ankiloom.dict_engine.demo_dict import build_demo_dictionaries, resolve_demo_assets_dir
from ankiloom.dict_engine.raw_index import _ENTRY_SEP, RawDictStore, build_raw_sqlite
from ankiloom.dict_engine.tier_l1 import (
    STANDARD_JSONL_SCHEMA_VERSION,
    L1JsonParser,
    StandardJsonlEntry,
    import_jsonl_to_sqlite,
    normalize_l1_audio_uri,
    render_l1_json_to_html,
)
from ankiloom.models import CardProposal, SelectedFields
from tests.helpers.mdict_fixture import write_synthetic_mdx

runner = CliRunner()


def test_standard_jsonl_pydantic_contract_validation_and_normalization() -> None:
    entry = StandardJsonlEntry.model_validate(
        {
            "headword": "  ephemeral  ",
            "lang": "EN",
            "aliases": [" ephemerals ", "EPHEMERALS", ""],
            "pronunciations": [
                {"text": " /ɪˈfem.ər.əl/ ", "region": "UK", "audio_path": "en\\ephemeral_uk.mp3"},
                {"text": "/əˈfem.ɚ.əl/", "region": "US", "audio_path": "https://cdn.example/us.mp3"},
            ],
            "senses": [
                {
                    "pos": " adj. ",
                    "definition": " lasting for only a very short time ",
                    "translation": " 短暂的；转瞬即逝的 ",
                    "examples": [
                        {
                            "text": "Autumn foliage is ephemeral.",
                            "translation": "秋叶转瞬即逝。",
                            "audio_path": "en/ex1.mp3",
                        }
                    ],
                }
            ],
            "tags": [" C2 ", "GRE", "C2", ""],
            "notes": " 源自希腊语 ephēmeros ",
        }
    )
    assert entry.headword == "ephemeral"
    assert entry.lang == "en"
    assert entry.aliases == ["ephemerals"]
    assert entry.tags == ["C2", "GRE"]
    assert entry.notes == "源自希腊语 ephēmeros"
    assert entry.pronunciations[0].audio_path == "en/ephemeral_uk.mp3"
    assert normalize_l1_audio_uri(entry.pronunciations[0].audio_path) == "local://en/ephemeral_uk.mp3"
    # External http(s) URL is allowed in contract (for escape hatch) but never routed to MediaResolver
    assert normalize_l1_audio_uri(entry.pronunciations[1].audio_path) is None

    # Extra unknown field rejected strictly
    with pytest.raises(ValidationError):
        StandardJsonlEntry.model_validate(
            {
                "headword": "ephemeral",
                "lang": "en",
                "senses": [{"definition": "short-lived"}],
                "unexpected_key": "boom",
            }
        )

    # Empty senses rejected
    with pytest.raises(ValidationError):
        StandardJsonlEntry.model_validate({"headword": "ephemeral", "lang": "en", "senses": []})

    # Invalid lang code rejected
    with pytest.raises(ValidationError):
        StandardJsonlEntry.model_validate(
            {"headword": "ephemeral", "lang": "english_invalid", "senses": [{"definition": "x"}]}
        )

    # Unsafe audio_path (path traversal / absolute path / javascript:) rejected
    for bad_audio in ("../secret.mp3", "/etc/passwd", "javascript:alert(1)", "file:///tmp/a.mp3"):
        with pytest.raises(ValidationError):
            StandardJsonlEntry.model_validate(
                {
                    "headword": "test",
                    "lang": "en",
                    "pronunciations": [{"text": "/t/", "audio_path": bad_audio}],
                    "senses": [{"definition": "x"}],
                }
            )


def test_import_jsonl_skips_invalid_lines_indexes_aliases_and_preserves_existing_on_total_failure(
    tmp_path: Path,
) -> None:
    jsonl_path = tmp_path / "mixed.jsonl"
    lines = [
        json.dumps(
            {
                "headword": "曖昧",
                "lang": "ja",
                "aliases": ["あいまい", "曖昧"],  # self-alias must be ignored
                "pronunciations": [{"text": "あいまい [0]", "region": "pitch"}],
                "senses": [
                    {
                        "pos": "形動",
                        "definition": "含糊不清的，模棱两可的",
                        "examples": [
                            {
                                "text": "彼の返事はいつも曖昧だ。",
                                "translation": "他的答复总是含糊其辞。",
                            }
                        ],
                    }
                ],
                "tags": ["JLPT-N1", "常用"],
                "notes": "",
            },
            ensure_ascii=False,
        ),
        "{not valid json",  # line 2: invalid JSON
        "",  # line 3: blank line (ignored, not counted as error)
        json.dumps({"word": "legacy_kaikki", "senses": [{"glosses": ["old"]}]}),  # line 4: legacy format
        json.dumps(
            {
                "headword": "run",
                "lang": "en",
                "aliases": ["ran", "running"],
                "pronunciations": [{"text": "/rʌn/", "region": "UK", "audio_path": "en/run.mp3"}],
                "senses": [{"pos": "v.", "definition": "to move swiftly on foot"}],
            },
            ensure_ascii=False,
        ),
        json.dumps(
            {
                "headword": "愛舞",
                "lang": "ja",
                "aliases": ["あいまい"],  # shares alias with 曖昧 -> 1-to-many fan-out
                "senses": [{"pos": "名", "definition": "synthetic homophone entry"}],
            },
            ensure_ascii=False,
        ),
    ]
    jsonl_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    out_db = tmp_path / "mixed.sqlite"
    report = import_jsonl_to_sqlite(jsonl_path, out_db, dict_title="Mixed Test")

    assert report.entry_count == 3
    assert report.alias_count == 4  # あいまい(->曖昧), ran, running, あいまい(->愛舞)
    assert report.skipped_count == 2
    assert [err.line_no for err in report.errors] == [2, 4]
    assert report.detected_langs == ["ja", "en"]
    assert out_db.is_file()

    # Alias lookup: single alias hit ('running' -> 'run')
    store = RawDictStore(out_db, dict_id="mixed")
    res_en = store.lookup_sync("running")
    assert res_en.resolved_key == "run"
    assert res_en.html is not None
    parsed_en = L1JsonParser().parse("mixed", res_en.resolved_key, res_en.html)
    assert parsed_en.pronunciations[0].value == "/rʌn/"
    assert parsed_en.pronunciations[0].variant == "uk"
    assert parsed_en.pronunciations[0].audio_uri == "local://en/run.mp3"

    # Alias lookup: 1-to-many homophone merge ('あいまい' -> 曖昧 + 愛舞)
    res_ja = store.lookup_sync("あいまい")
    assert res_ja.html is not None
    assert _ENTRY_SEP in res_ja.html
    parsed_ja = L1JsonParser().parse("mixed", res_ja.resolved_key or "あいまい", res_ja.html)
    assert any(p.system == "pitch_accent" and p.value == "あいまい [0]" for p in parsed_ja.pronunciations)
    assert len(parsed_ja.definition_items) == 2

    # All-invalid JSONL must NOT overwrite existing healthy SQLite
    existing_size = out_db.stat().st_size
    bad_jsonl = tmp_path / "all_bad.jsonl"
    bad_jsonl.write_text('{"word": "old"}\nnot-json\n', encoding="utf-8")
    bad_report = import_jsonl_to_sqlite(bad_jsonl, out_db)
    assert bad_report.entry_count == 0
    assert bad_report.skipped_count == 2
    assert out_db.stat().st_size == existing_size


def test_cli_dict_import_jsonl_mount_and_inspect(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    template_path = tmp_path / "config.template.yaml"
    template_content = '# keep me untouched\nversion: "1.6"\ndictionaries:\n  ja:\n    sources: []\n'
    template_path.write_text(template_content, encoding="utf-8")

    src_jsonl = tmp_path / "ja_sample.jsonl"
    src_jsonl.write_text(
        json.dumps(
            {
                "headword": "曖昧",
                "lang": "ja",
                "aliases": ["あいまい"],
                "pronunciations": [{"text": "あいまい [0]", "region": "pitch"}],
                "senses": [{"pos": "形動", "definition": "含糊不清的"}],
                "tags": ["JLPT-N1"],
            },
            ensure_ascii=False,
        )
        + "\n{broken line\n",
        encoding="utf-8",
    )

    # inspect-dict reports standard schema compliance & line error
    res_inspect = runner.invoke(cli.app, ["inspect-dict", str(src_jsonl), "--json"])
    assert res_inspect.exit_code == 0, res_inspect.output
    insp = json.loads(res_inspect.output)
    assert insp["schema_version"] == STANDARD_JSONL_SCHEMA_VERSION
    assert insp["supported"] is True
    assert insp["valid_count"] == 1
    assert insp["invalid_count"] == 1
    assert insp["alias_count"] == 1
    assert insp["detected_langs"] == ["ja"]
    assert insp["sample_errors"][0]["line_no"] == 2

    # dict import-jsonl with --mount writes SQLite & mounts into config.local.yaml
    cfg_path = tmp_path / "config.local.yaml"
    res_imp = runner.invoke(
        cli.app,
        [
            "dict",
            "import-jsonl",
            str(src_jsonl),
            "--dict-id",
            "ja_std",
            "--label",
            "标准日语词典",
            "--mount",
            "--config",
            str(cfg_path),
            "--json",
        ],
    )
    assert res_imp.exit_code == 0, res_imp.output
    imp_data = json.loads(res_imp.output)
    assert imp_data["entry_count"] == 1
    assert imp_data["alias_count"] == 1
    assert imp_data["skipped_count"] == 1
    assert imp_data["mounted"] is True
    assert imp_data["mounted_lang"] == "ja"
    assert Path(imp_data["sqlite_path"]).is_file()

    # Template must never be modified
    assert template_path.read_text(encoding="utf-8") == template_content
    cfg = load_config(cfg_path)
    mounted_src = cfg.dictionaries.get_source("ja_std", lang="ja")
    assert mounted_src is not None
    assert mounted_src.tier == "L1_JSON"
    assert mounted_src.label == "标准日语词典"

    # All-invalid JSONL fails with non-zero exit code
    all_bad = tmp_path / "bad.jsonl"
    all_bad.write_text('{"word": "legacy"}\n', encoding="utf-8")
    res_bad = runner.invoke(
        cli.app, ["dict", "import-jsonl", str(all_bad), "--dict-id", "bad_dict"]
    )
    assert res_bad.exit_code != 0


def test_builtin_assets_demo_dictionaries_are_strictly_valid(tmp_path: Path) -> None:
    assets_dir = resolve_demo_assets_dir()
    assert (assets_dir / "demo_en.jsonl").is_file()
    assert (assets_dir / "demo_ja.jsonl").is_file()

    specs = build_demo_dictionaries(tmp_path / "dicts")
    by_id = {s.id: s for s in specs}
    assert 8 <= by_id["demo_en"].entry_count <= 10
    assert 8 <= by_id["demo_ja"].entry_count <= 10
    assert by_id["demo_en"].alias_count >= 10
    assert by_id["demo_ja"].alias_count >= 9

    # Verify alias lookup on demo_ja ('あいまい' -> '曖昧') and demo_en ('alleviating' -> 'alleviate')
    ja_store = RawDictStore(by_id["demo_ja"].sqlite_path, dict_id="demo_ja")
    ja_hit = ja_store.lookup_sync("あいまい")
    assert ja_hit.resolved_key == "曖昧"
    assert ja_hit.html is not None

    en_store = RawDictStore(by_id["demo_en"].sqlite_path, dict_id="demo_en")
    en_hit = en_store.lookup_sync("alleviating")
    assert en_hit.resolved_key == "alleviate"
    assert en_hit.html is not None


@pytest.mark.asyncio
async def test_l1_multi_source_aggregation_and_semantic_raw_html_preview(tmp_path: Path) -> None:
    # Build an L1 standard JSONL dict + an L2 MDX dict to test multi-source compatibility & HTML preview
    l1_jsonl = tmp_path / "std_en.jsonl"
    l1_jsonl.write_text(
        json.dumps(
            {
                "headword": "ephemeral",
                "lang": "en",
                "aliases": ["ephemerals"],
                "pronunciations": [
                    {"text": "/ɪˈfem.ər.əl/", "region": "UK", "audio_path": "en/ephemeral_uk.mp3"},
                    {"text": "/əˈfem.ɚ.əl/", "region": "US", "audio_path": "https://cdn.example/us.mp3"},
                ],
                "senses": [
                    {
                        "pos": "adj.",
                        "definition": "lasting for only a very short time <script>alert(1)</script>",
                        "translation": "短暂的",
                        "examples": [
                            {
                                "text": "Fame is largely ephemeral.",
                                "translation": "名声大多转瞬即逝。",
                            }
                        ],
                    },
                    {
                        "pos": "adj.",
                        "definition": "fading rapidly after appearing",
                    },
                    {
                        "pos": "n.",
                        "definition": "a short-lived plant or organism",
                    },
                ],
                "tags": ["C2", "GRE"],
                "notes": "源自希腊语 ephēmeros。",
            },
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )
    l1_db = tmp_path / "std_en.sqlite"
    assert import_jsonl_to_sqlite(l1_jsonl, l1_db).entry_count == 1

    l2_mdx = tmp_path / "l2.mdx"
    write_synthetic_mdx(
        l2_mdx,
        [("ephemeral", '<div class="sense"><span class="def">brief</span></div>')],
    )
    l2_db = tmp_path / "l2.sqlite"
    build_raw_sqlite(l2_mdx, l2_db, include_mdd=False)

    cfg = AppConfig(
        storage=StorageConfig(
            sqlite_state_db=str(tmp_path / "wb.db"),
            sqlite_dict_cache_db=str(tmp_path / "cache.db"),
            tts_cache_dir=str(tmp_path / "tts"),
            local_media_dir=str(tmp_path / "media"),
        ),
        dictionaries=DictionariesConfig(
            {
                "en": LanguageDictionariesConfig(
                    sources=[
                        DictionarySourceConfig(
                            id="std_en",
                            label="标准英语库",
                            tier="L1_JSON",
                            trigger_mode="always",
                            raw_sqlite_path=str(l1_db),
                        ),
                        DictionarySourceConfig(
                            id="l2_mini",
                            label="L2 辅助",
                            tier="L2_CSS",
                            trigger_mode="always",
                            raw_sqlite_path=str(l2_db),
                            selectors={"sense_block": ".sense", "definition": ".def"},
                        ),
                    ],
                    field_priority=FieldPriorityConfig(
                        ipa=["std_en", "l2_mini"],
                        word_audio=["std_en", "l2_mini"],
                        definition=["std_en", "l2_mini"],
                        examples=["std_en", "l2_mini"],
                    ),
                )
            }
        ),
    )

    # Aggregator merges L1 (via alias!) and L2 cleanly
    cache_repo = DictCacheRepo(tmp_path / "agg_cache.db")
    await cache_repo.init_db()
    agg = DictionaryAggregator(cfg, cache_repo)
    proposal = CardProposal(lang="en", selected_fields=SelectedFields(headword="ephemerals"))
    enriched = await agg.enrich_proposal(proposal)
    assert enriched.selected_fields.ipa == "/ɪˈfem.ər.əl/"
    assert enriched.selected_fields.word_audio_uri == "local://en/ephemeral_uk.mp3"
    assert len(enriched.candidates.definition_items) == 3

    # Full FastAPI /raw-html endpoint returns semantic HTML for L1_JSON and raw HTML for L2_CSS
    def online_anki(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"result": [], "error": None})

    app = create_app(
        cfg,
        config_path=tmp_path / "config.local.yaml",
        anki_client=AnkiConnectClient(
            cfg.anki, http_client=httpx.AsyncClient(transport=httpx.MockTransport(online_anki))
        ),
    )
    await app.state.container.workbench_repo.init_db()
    await app.state.container.cache_repo.init_db()

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        pid = (await client.post("/api/intake/paste", json={"text": "ephemeral"})).json()[
            "proposal_ids"
        ][0]
        await client.get(f"/api/proposals/{pid}")
        raw_res = await client.get(f"/api/proposals/{pid}/raw-html")
        assert raw_res.status_code == 200
        entries_by_id = {e["dict_id"]: e for e in raw_res.json()["entries"]}

        l1_html = entries_by_id["std_en"]["html"]
        assert '<h2 class="al-l1-headword">ephemeral</h2>' in l1_html
        assert ">C2</span>" in l1_html
        assert ">GRE</span>" in l1_html
        assert 'href="local://en/ephemeral_uk.mp3"' in l1_html
        assert 'href="https://cdn.example/us.mp3"' in l1_html
        # POS grouped: adj. appears once as a group header covering 2 senses, n. as a second group
        assert l1_html.count('<div class="al-l1-pos">adj.</div>') == 1
        assert l1_html.count('<div class="al-l1-pos">n.</div>') == 1
        assert "源自希腊语 ephēmeros。" in l1_html
        # Collapsible raw JSON block at bottom (collapsed by default -> no 'open' attribute)
        assert '<details class="al-l1-raw-json"><summary>原始 JSON</summary>' in l1_html
        # XSS script tag strictly escaped
        assert "<script>alert(1)</script>" not in l1_html
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in l1_html

        # L2_CSS entry still passes through unpolluted raw HTML
        assert entries_by_id["l2_mini"]["html"] == '<div class="sense"><span class="def">brief</span></div>'


def test_render_l1_json_to_html_gracefully_handles_non_standard_payload() -> None:
    rendered = render_l1_json_to_html('{"legacy": "<img onerror=alert(1)>"}')
    assert "非标准契约格式" in rendered
    assert "<img onerror=alert(1)>" not in rendered
    assert "&lt;img onerror=alert(1)&gt;" in rendered
