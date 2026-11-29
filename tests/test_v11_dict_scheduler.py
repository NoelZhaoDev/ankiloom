from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from ankiloom.anki.client import AnkiConnectClient
from ankiloom.api.app import create_app
from ankiloom.config import (
    AppConfig,
    DictionariesConfig,
    DictionarySourceConfig,
    FieldPriorityConfig,
    LanguageDictionariesConfig,
    LLMConfig,
    LLMProviderConfig,
    StorageConfig,
)
from ankiloom.db.cache_repo import DictCacheRepo
from ankiloom.db.connection import open_sqlite_sync
from ankiloom.dict_engine.aggregator import DictionaryAggregator
from ankiloom.dict_engine.raw_index import RAW_INDEX_SCHEMA
from ankiloom.dict_engine.tier_l1 import build_l1_json_sqlite
from ankiloom.llm.client import LLMClient
from ankiloom.models import CardProposal, ProposalStatus, SelectedFields, utc_now_iso


def _create_raw_html_sqlite(db_path: Path, entries: dict[str, str], title: str = "Test Dict") -> None:
    with open_sqlite_sync(db_path, read_only=False) as conn:
        conn.executescript(RAW_INDEX_SCHEMA)
        conn.executemany(
            "INSERT INTO entries (key, key_lower, html) VALUES (?, ?, ?)",
            [(k, k.lower(), v) for k, v in entries.items()],
        )
        conn.executemany(
            "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
            [
                ("dict_title", title),
                ("entry_count", str(len(entries))),
                ("built_at", utc_now_iso()),
            ],
        )
        conn.commit()


def _create_l1_sqlite(db_path: Path, docs: list[dict]) -> None:
    jsonl_path = db_path.with_suffix(".jsonl")
    jsonl_path.write_text(
        "\n".join(json.dumps(d, ensure_ascii=False) for d in docs) + "\n",
        encoding="utf-8",
    )
    build_l1_json_sqlite(jsonl_path, db_path)


@pytest.mark.asyncio
async def test_multi_source_parallel_dedup_audio_preference_and_field_priority(
    tmp_path: Path,
) -> None:
    """Spec V1.1 §5.1:
    Two same-lang `always` dicts with 1 duplicate example (one with audio, one without):
    - Both dicts run (no short-circuit)
    - Duplicate example keeps the version with audio_uri
    - Within the same dict, native-audio examples sort ahead of no-audio examples
    - ipa, word_audio, definition, examples independently follow field_priority
    - Candidates carry source_dict & source_label
    - Missing SQLite source is skipped gracefully without blocking sibling dicts
    - Other-language dicts are strictly isolated
    """
    dict_a_db = tmp_path / "oald9.sqlite"
    dict_b_db = tmp_path / "ldoce6.sqlite"
    dict_ja_db = tmp_path / "ja_dict.sqlite"

    _create_l1_sqlite(
        dict_a_db,
        [
            {
                "headword": "record",
                "lang": "en",
                "pronunciations": [
                    {
                        "text": "/ˈrek.ɔːd/",
                        "region": "UK",
                        "audio_path": "mdd://oald9/record_uk.mp3",
                    }
                ],
                "senses": [
                    {
                        "definition": "OALD definition of record",
                        "examples": [
                            {
                                "text": "She broke the world record!",
                                "translation": "她打破了世界纪录。",
                                "audio_path": None,  # duplicate WITHOUT audio
                            },
                            {
                                "text": "OALD unique sentence without audio.",
                                "translation": "牛津独有例句（无音）。",
                                "audio_path": None,
                            },
                            {
                                "text": "OALD unique sentence with audio.",
                                "translation": "牛津独有例句（有音）。",
                                "audio_path": "mdd://oald9/oald_ex.mp3",
                            },
                        ],
                    }
                ],
            }
        ],
    )

    _create_l1_sqlite(
        dict_b_db,
        [
            {
                "headword": "record",
                "lang": "en",
                "pronunciations": [
                    {
                        "text": "/ˈrɛk.ɚd/",
                        "region": "US",
                        "audio_path": "mdd://ldoce6/record_us.mp3",
                    }
                ],
                "senses": [
                    {
                        "definition": "LDOCE definition of record",
                        "examples": [
                            {
                                "text": "LDOCE silent sentence first.",
                                "translation": "朗文无音频句。",
                                "audio_path": None,
                            },
                            {
                                "text": "  she broke the world record. ",
                                "translation": "她破了世界纪录。",
                                "audio_path": "mdd://ldoce6/ex_world_record.mp3",  # duplicate WITH audio!
                            },
                        ],
                    }
                ],
            }
        ],
    )

    _create_l1_sqlite(
        dict_ja_db,
        [
            {
                "headword": "record",
                "lang": "ja",
                "pronunciations": [{"text": "レコード", "region": "kana"}],
                "senses": [{"definition": "Japanese leak must NEVER appear in en"}],
            }
        ],
    )

    cfg = AppConfig(
        dictionaries=DictionariesConfig(
            {
                "en": LanguageDictionariesConfig(
                    sources=[
                        DictionarySourceConfig(
                            id="oald9",
                            label="牛津高阶 9",
                            enabled=True,
                            tier="L1_JSON",
                            trigger_mode="always",
                            raw_sqlite_path=str(dict_a_db),
                        ),
                        DictionarySourceConfig(
                            id="ldoce6",
                            label="朗文 6",
                            enabled=True,
                            tier="L1_JSON",
                            trigger_mode="always",
                            raw_sqlite_path=str(dict_b_db),
                        ),
                        DictionarySourceConfig(
                            id="missing_dict",
                            label="缺失词典",
                            enabled=True,
                            tier="L2_CSS",
                            trigger_mode="always",
                            raw_sqlite_path=str(tmp_path / "does_not_exist.sqlite"),
                        ),
                    ],
                    # Intentionally distinct field priorities to verify independent selection
                    field_priority=FieldPriorityConfig(
                        ipa=["oald9", "ldoce6"],
                        word_audio=["ldoce6", "oald9"],
                        definition=["ldoce6", "oald9"],
                        examples=["ldoce6", "oald9"],
                    ),
                ),
                "ja": LanguageDictionariesConfig(
                    sources=[
                        DictionarySourceConfig(
                            id="ja_dict",
                            label="日文词典",
                            enabled=True,
                            tier="L1_JSON",
                            trigger_mode="always",
                            raw_sqlite_path=str(dict_ja_db),
                        )
                    ]
                ),
            }
        )
    )

    cache = DictCacheRepo(tmp_path / "cache.db")
    await cache.init_db()
    agg = DictionaryAggregator(cfg, cache)

    proposal = CardProposal(lang="en", selected_fields=SelectedFields(headword="record"))
    enriched = await agg.enrich_proposal(proposal)

    assert enriched.status == ProposalStatus.ENRICHED
    assert set(enriched.parser_trace.sources_used) == {"oald9", "ldoce6"}
    # Missing SQLite produces a non-blocking warning
    assert any("missing_dict" in w for w in enriched.parser_trace.warnings)
    # Language isolation: ja_dict must not leak into en
    assert all(p.source_dict != "ja_dict" for p in enriched.candidates.pronunciations)
    assert all("Japanese leak" not in d for d in enriched.candidates.definitions)

    # Independent field-level priority selection
    assert enriched.selected_fields.ipa == "/ˈrek.ɔːd/"  # oald9 > ldoce6
    assert enriched.selected_fields.word_audio_uri == "mdd://ldoce6/record_us.mp3"  # ldoce6 > oald9
    assert enriched.selected_fields.definition == "LDOCE definition of record"  # ldoce6 > oald9

    # Candidate pool union + dedup + priority/audio sorting:
    # ldoce6 ranks first: its audio example ("she broke the world record.") sorts before its silent one
    # oald9 ranks second: its audio example sorts before its silent one; duplicate from oald9 is dropped!
    exs = enriched.candidates.examples
    assert len(exs) == 4
    assert exs[0].source_dict == "ldoce6"
    assert exs[0].source_label == "朗文 6"
    assert exs[0].audio_uri == "mdd://ldoce6/ex_world_record.mp3"
    assert exs[1].source_dict == "ldoce6"
    assert exs[1].audio_uri is None
    assert exs[2].source_dict == "oald9"
    assert exs[2].source_label == "牛津高阶 9"
    assert exs[2].audio_uri == "mdd://oald9/oald_ex.mp3"
    assert exs[3].source_dict == "oald9"
    assert exs[3].audio_uri is None

    # Every pronunciation carries source_dict and source_label
    assert any(
        p.source_dict == "oald9" and p.source_label == "牛津高阶 9"
        for p in enriched.candidates.pronunciations
    )
    assert any(
        p.source_dict == "ldoce6" and p.source_label == "朗文 6"
        for p in enriched.candidates.pronunciations
    )


@pytest.mark.asyncio
async def test_fallback_l3_triggered_only_when_condition_matches(tmp_path: Path) -> None:
    """Spec V1.1 §5.2:
    1 `always` dict + 1 `fallback` (examples_empty) L3 dict:
    - When `always` returns examples -> L3 call count == 0
    - When `always` returns NO examples -> L3 call count == 1
    """
    always_db = tmp_path / "always_l1.sqlite"
    fallback_l3_db = tmp_path / "collins_l3.sqlite"

    _create_l1_sqlite(
        always_db,
        [
            {
                "headword": "has_example",
                "lang": "en",
                "pronunciations": [{"text": "/hæz/"}],
                "senses": [
                    {
                        "definition": "with example",
                        "examples": [{"text": "Always dict already has an example."}],
                    }
                ],
            },
            {
                "headword": "no_example",
                "lang": "en",
                "pronunciations": [{"text": "/noʊ/"}],
                "senses": [{"definition": "definition only, no examples", "examples": []}],
            },
        ],
    )

    _create_raw_html_sqlite(
        fallback_l3_db,
        {
            "has_example": "<div><b>has_example</b> fallback html</div>",
            "no_example": '<div><b>no_example</b> <a href="sound://ex_fb.mp3">Play</a> Example: This came from fallback L3.</div>',
        },
        title="Collins Legacy",
    )

    l3_calls = 0

    def llm_handler(_request: httpx.Request) -> httpx.Response:
        nonlocal l3_calls
        l3_calls += 1
        content = json.dumps(
            {
                "ipa": "/noʊ/",
                "word_audio_uri": None,
                "definitions": ["L3 fallback definition"],
                "examples": [
                    {
                        "text": "This came from fallback L3.",
                        "translation": "来自兜底 L3 的例句。",
                        "audio_uri": "mdd://collins_legacy/ex_fb.mp3",
                    }
                ],
            },
            ensure_ascii=False,
        )
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    cfg = AppConfig(
        llm=LLMConfig(
            default_provider="mock",
            providers={
                "mock": LLMProviderConfig(
                    base_url="http://mock.local/v1", api_key="k", model="qwen", max_retries=0
                )
            },
            task_routing={"l3_mdx_extraction": "mock"},
        ),
        dictionaries=DictionariesConfig(
            {
                "en": LanguageDictionariesConfig(
                    sources=[
                        DictionarySourceConfig(
                            id="always_dict",
                            label="主力词典",
                            tier="L1_JSON",
                            trigger_mode="always",
                            raw_sqlite_path=str(always_db),
                        ),
                        DictionarySourceConfig(
                            id="collins_legacy",
                            label="柯林斯旧版",
                            tier="L3_LLM",
                            trigger_mode="fallback",
                            fallback_when=["examples_empty"],
                            raw_sqlite_path=str(fallback_l3_db),
                        ),
                    ],
                    field_priority=FieldPriorityConfig(
                        examples=["always_dict", "collins_legacy"]
                    ),
                )
            }
        ),
    )

    llm_client = LLMClient(
        cfg.llm, http_client=httpx.AsyncClient(transport=httpx.MockTransport(llm_handler))
    )
    cache = DictCacheRepo(tmp_path / "cache.db")
    await cache.init_db()
    agg = DictionaryAggregator(cfg, cache, llm_client=llm_client)

    # Case 1: `always` already returned examples -> fallback L3 MUST NOT be called
    p1 = CardProposal(lang="en", selected_fields=SelectedFields(headword="has_example"))
    res1 = await agg.enrich_proposal(p1, allow_slow_l3=True)
    assert l3_calls == 0
    assert res1.parser_trace.pending_l3_dicts == []
    assert len(res1.candidates.examples) == 1

    # Case 2a: fast path (allow_slow_l3=False) records pending_l3_dicts without calling LLM
    p2_fast = CardProposal(lang="en", selected_fields=SelectedFields(headword="no_example"))
    res2_fast = await agg.enrich_proposal(p2_fast, allow_slow_l3=False)
    assert l3_calls == 0
    assert res2_fast.parser_trace.pending_l3_dicts == ["collins_legacy"]

    # Case 2b: slow path (allow_slow_l3=True) triggers fallback L3 exactly ONCE
    res2_slow = await agg.enrich_proposal(res2_fast, allow_slow_l3=True)
    assert l3_calls == 1
    assert res2_slow.parser_trace.pending_l3_dicts == []
    assert len(res2_slow.candidates.examples) == 1
    assert res2_slow.candidates.examples[0].source_dict == "collins_legacy"
    assert res2_slow.candidates.examples[0].source_label == "柯林斯旧版"
    assert res2_slow.candidates.examples[0].audio_uri == "mdd://collins_legacy/ex_fb.mp3"


@pytest.mark.asyncio
async def test_on_demand_enrich_merges_candidates_without_overwriting_user_edits(
    tmp_path: Path,
) -> None:
    """Spec V1.1 §5.3:
    After user manually edits selected_fields.definition, POST /api/proposals/{id}/enrich/{dict_id}:
    - Appends new candidates and raw_html_refs from the on_demand dictionary
    - Leaves manually edited selected_fields.definition completely untouched
    """
    main_db = tmp_path / "ldoce6.sqlite"
    etym_db = tmp_path / "etymonline.sqlite"

    _create_l1_sqlite(
        main_db,
        [
            {
                "headword": "salary",
                "lang": "en",
                "pronunciations": [{"text": "/ˈsæl.ər.i/"}],
                "senses": [
                    {
                        "definition": "n. 薪水",
                        "examples": [{"text": "She earns a high salary."}],
                    }
                ],
            }
        ],
    )
    _create_l1_sqlite(
        etym_db,
        [
            {
                "headword": "salary",
                "lang": "en",
                "pronunciations": [{"text": "/ˈsæləri/ (etym)"}],
                "senses": [
                    {
                        "definition": "From Latin salarium (salt money).",
                        "examples": [
                            {
                                "text": "Roman soldiers received a salt salary.",
                                "translation": "罗马士兵领取盐饷。",
                            }
                        ],
                    }
                ],
            }
        ],
    )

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
                            id="ldoce6",
                            label="朗文 6",
                            tier="L1_JSON",
                            trigger_mode="always",
                            raw_sqlite_path=str(main_db),
                        ),
                        DictionarySourceConfig(
                            id="etymonline",
                            label="词源词典",
                            tier="L1_JSON",
                            trigger_mode="on_demand",
                            raw_sqlite_path=str(etym_db),
                        ),
                    ]
                )
            }
        ),
    )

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
        paste = await client.post("/api/intake/paste", json={"text": "salary"})
        assert paste.status_code == 200
        pid = paste.json()["proposal_ids"][0]

        # Fast-path enrich: on_demand dict must NOT run automatically, but MUST appear in button list
        fast = await client.get(f"/api/proposals/{pid}")
        assert fast.status_code == 200
        data = fast.json()
        assert len(data["candidates"]["examples"]) == 1
        assert data["available_on_demand_dicts"] == [
            {"id": "etymonline", "label": "词源词典", "tier": "L1_JSON", "triggered": False}
        ]

        # User manually edits definition
        custom_def = "我手动修改过的专属释义（严禁覆盖）"
        patched = await client.patch(f"/api/proposals/{pid}", json={"definition": custom_def})
        assert patched.status_code == 200
        assert patched.json()["selected_fields"]["definition"] == custom_def

        # Trigger on_demand dict via POST /api/proposals/{id}/enrich/{dict_id}
        enrich_res = await client.post(f"/api/proposals/{pid}/enrich/etymonline")
        assert enrich_res.status_code == 200
        body = enrich_res.json()
        assert body["dict_id"] == "etymonline"
        assert body["dict_label"] == "词源词典"
        assert len(body["added_examples"]) == 1
        assert body["added_examples"][0]["source_dict"] == "etymonline"
        assert body["added_examples"][0]["source_label"] == "词源词典"
        assert len(body["added_definitions"]) == 1

        updated = body["proposal"]
        # Iron rule: manually edited definition MUST remain intact
        assert updated["selected_fields"]["definition"] == custom_def
        assert len(updated["candidates"]["examples"]) == 2
        assert any(ref["dict_id"] == "etymonline" for ref in updated["raw_html_refs"])
        assert updated["available_on_demand_dicts"][0]["triggered"] is True
