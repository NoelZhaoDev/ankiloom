from __future__ import annotations

import json
from pathlib import Path

import pytest

from ankiloom.config import AppConfig, DictionariesConfig, DictionarySourceConfig
from ankiloom.db.cache_repo import DictCacheRepo
from ankiloom.dict_engine.aggregator import DictionaryAggregator
from ankiloom.dict_engine.raw_index import build_raw_sqlite
from ankiloom.dict_engine.tier_l1 import build_l1_json_sqlite
from ankiloom.models import CardProposal, ProposalStatus, SelectedFields


@pytest.mark.asyncio
async def test_l1_l2_waterfall_priority_and_cache_versioning(
    tmp_path: Path, synthetic_mdict_files: tuple[Path, Path]
) -> None:
    mdx_path, _ = synthetic_mdict_files
    l2_sqlite = tmp_path / "mini_l2.sqlite"
    build_raw_sqlite(mdx_path, l2_sqlite)

    # Build L1 Kaikki JSONL SQLite
    kaikki_jsonl = tmp_path / "kaikki.jsonl"
    kaikki_doc = {
        "word": "record",
        "pos": "noun",
        "sounds": [{"ipa": "/ˈɹɛk.ɚd/", "tags": ["US"]}],
        "senses": [
            {
                "glosses": ["An item of information put into a temporary or permanent physical medium."],
                "examples": [
                    {
                        "text": "The doctor checked my medical record.",
                        "translation": "医生查看了我的病历。",
                    }
                ],
            }
        ],
    }
    kaikki_jsonl.write_text(json.dumps(kaikki_doc, ensure_ascii=False) + "\n", encoding="utf-8")
    l1_sqlite = tmp_path / "kaikki_en.sqlite"
    assert build_l1_json_sqlite(kaikki_jsonl, l1_sqlite) == 1

    cfg = AppConfig(
        dictionaries=DictionariesConfig(
            sources=[
                DictionarySourceConfig(
                    id="mini_l2",
                    lang="en",
                    tier="L2_CSS",
                    raw_sqlite_path=str(l2_sqlite),
                    parser_version="1.0.0",
                    selectors={
                        "ipa": ".PronCodes .PRON",
                        "word_audio": "a.speaker[href^='sound://']",
                        "sense_block": ".Sense",
                        "definition": ".DEF",
                        "example_block": ".EXAMPLE",
                        "example_text": ".ex-text",
                        "example_translation": ".ex-trans",
                        "example_audio": "a.speaker.exafile[href^='sound://']",
                    },
                ),
                DictionarySourceConfig(
                    id="kaikki_en",
                    lang="en",
                    tier="L1_JSON",
                    raw_sqlite_path=str(l1_sqlite),
                    parser_version="1.0.0",
                ),
            ],
            priority_by_lang={
                "en": {
                    "ipa": ["mini_l2", "kaikki_en"],
                    "word_audio": ["mini_l2", "kaikki_en"],
                    "examples": ["mini_l2", "kaikki_en"],
                }
            },
        )
    )

    cache_repo = DictCacheRepo(tmp_path / "dict_cache.db")
    await cache_repo.init_db()
    aggregator = DictionaryAggregator(cfg, cache_repo)

    # First lookup: cache miss, merges L2 + L1 in priority order
    p1 = CardProposal(lang="en", selected_fields=SelectedFields(headword="record"))
    enriched = await aggregator.enrich_proposal(p1)

    assert enriched.status == ProposalStatus.ENRICHED
    assert enriched.parser_trace.cache_hit is False
    assert enriched.parser_trace.tier_used == "L2_CSS"
    assert enriched.selected_fields.ipa == "/ˈrek.ɔːd/"
    assert enriched.selected_fields.word_audio_uri == "mdd://mini_l2/record_us.mp3"
    assert "n. 纪录；唱片" in enriched.selected_fields.definition
    assert len(enriched.candidates.examples) == 3
    assert enriched.candidates.examples[0].source == "mini_l2"
    assert enriched.candidates.examples[0].audio_uri == "mdd://mini_l2/ex_record_1.mp3"
    assert enriched.candidates.examples[1].audio_uri is None  # no native audio -> TTS on select
    assert enriched.candidates.examples[2].source == "kaikki_en"
    assert len(enriched.raw_html_refs) == 2

    # Second lookup: instant cache hit
    p2 = CardProposal(lang="en", selected_fields=SelectedFields(headword="record"))
    enriched2 = await aggregator.enrich_proposal(p2)
    assert enriched2.parser_trace.cache_hit is True
    assert enriched2.selected_fields.ipa == "/ˈrek.ɔːd/"

    # Bumping parser_version invalidates cache cleanly
    cfg.dictionaries.sources[0].parser_version = "2.0.0"
    p3 = CardProposal(lang="en", selected_fields=SelectedFields(headword="record"))
    enriched3 = await aggregator.enrich_proposal(p3)
    assert enriched3.parser_trace.cache_hit is False

    # Zero-hit headword still transitions to ENRICHED with empty candidates (Spec §4)
    p_miss = CardProposal(lang="en", selected_fields=SelectedFields(headword="zzzunmatched"))
    enriched_miss = await aggregator.enrich_proposal(p_miss)
    assert enriched_miss.status == ProposalStatus.ENRICHED
    assert enriched_miss.candidates.examples == []
