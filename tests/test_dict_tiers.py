from __future__ import annotations

import json
from pathlib import Path

import pytest

from ankiloom.config import (
    AppConfig,
    DictionariesConfig,
    DictionarySourceConfig,
    FieldPriorityConfig,
    LanguageDictionariesConfig,
)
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

    # Build Standard L1 JSONL SQLite
    l1_jsonl = tmp_path / "std_en.jsonl"
    l1_doc = {
        "headword": "record",
        "lang": "en",
        "pronunciations": [{"text": "/ˈɹɛk.ɚd/", "region": "US"}],
        "senses": [
            {
                "pos": "n.",
                "definition": "An item of information put into a temporary or permanent physical medium.",
                "examples": [
                    {
                        "text": "The doctor checked my medical record.",
                        "translation": "医生查看了我的病历。",
                    }
                ],
            }
        ],
    }
    l1_jsonl.write_text(json.dumps(l1_doc, ensure_ascii=False) + "\n", encoding="utf-8")
    l1_sqlite = tmp_path / "std_en.sqlite"
    assert build_l1_json_sqlite(l1_jsonl, l1_sqlite) == 1

    cfg = AppConfig(
        dictionaries=DictionariesConfig(
            {
                "en": LanguageDictionariesConfig(
                    sources=[
                        DictionarySourceConfig(
                            id="mini_l2",
                            label="Mini L2",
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
                            label="Kaikki EN",
                            tier="L1_JSON",
                            raw_sqlite_path=str(l1_sqlite),
                            parser_version="1.0.0",
                        ),
                    ],
                    field_priority=FieldPriorityConfig(
                        ipa=["mini_l2", "kaikki_en"],
                        word_audio=["mini_l2", "kaikki_en"],
                        definition=["mini_l2", "kaikki_en"],
                        examples=["mini_l2", "kaikki_en"],
                    ),
                )
            }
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
    cfg.dictionaries["en"].sources[0].parser_version = "2.0.0"
    p3 = CardProposal(lang="en", selected_fields=SelectedFields(headword="record"))
    enriched3 = await aggregator.enrich_proposal(p3)
    assert enriched3.parser_trace.cache_hit is False

    # Zero-hit headword still transitions to ENRICHED with empty candidates (Spec §4)
    p_miss = CardProposal(lang="en", selected_fields=SelectedFields(headword="zzzunmatched"))
    enriched_miss = await aggregator.enrich_proposal(p_miss)
    assert enriched_miss.status == ProposalStatus.ENRICHED
    assert enriched_miss.candidates.examples == []


def test_l2_css_multi_accent_entry_head_and_inline_ipa() -> None:
    from ankiloom.dict_engine.tier_l2 import L2CssParser

    html = """
    <div class="entry">
      <div class="head">
        <span class="ipa">/ˈrek<i>ə</i>rd/</span>
        <a href="sound://hwd/bre/rec_uk.mp3">UK</a>
        <a href="sound://hwd/ame/rec_us.mp3">US</a>
      </div>
      <div class="head">
        <span class="ipa">/rɪˈkɔːd/</span>
        <a href="sound://hwd/bre/rec_v_uk.mp3">UK</a>
        <a href="sound://hwd/ame/rec_v_us.mp3">US</a>
      </div>
      <div class="sense">
        <span class="def">a written account</span>
        <span class="defcn">记录</span>
        <div class="ex">
          <span class="en"><a href="sound://exa/ex1.mp3">Play</a> Keep a record.</span>
          <span class="cn">做记录。</span>
        </div>
      </div>
    </div>
    """
    src = DictionarySourceConfig(
        id="bilingual",
        tier="L2_CSS",
        raw_sqlite_path="unused.sqlite",
        selectors={
            "entry_head": "div.head",
            "ipa": "span.ipa",
            "word_audio": "a[href^='sound://hwd/']",
            "sense_block": "div.sense",
            "definition": "span.def",
            "definition_translation": "span.defcn",
            "example_block": "div.ex",
            "example_text": "span.en",
            "example_translation": "span.cn",
            "example_audio": "a[href^='sound://exa/']",
        },
    )
    entry = L2CssParser().parse(src, "record", html)
    assert [(p.variant, p.value, p.audio_uri) for p in entry.pronunciations] == [
        ("uk", "/ˈrekərd/", "mdd://bilingual/hwd/bre/rec_uk.mp3"),
        ("us", "/ˈrekərd/", "mdd://bilingual/hwd/ame/rec_us.mp3"),
        ("uk", "/rɪˈkɔːd/", "mdd://bilingual/hwd/bre/rec_v_uk.mp3"),
        ("us", "/rɪˈkɔːd/", "mdd://bilingual/hwd/ame/rec_v_us.mp3"),
    ]
    assert entry.definitions == ["记录 — a written account"]
    assert entry.examples[0].text == "Keep a record."
    assert entry.examples[0].translation == "做记录。"
    assert entry.examples[0].audio_uri == "mdd://bilingual/exa/ex1.mp3"
