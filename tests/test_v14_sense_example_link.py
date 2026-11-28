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
from ankiloom.dict_engine.raw_index import _ENTRY_SEP, build_raw_sqlite
from ankiloom.dict_engine.tier_l1 import L1JsonParser, build_l1_json_sqlite
from ankiloom.dict_engine.tier_l2 import L2CssParser
from ankiloom.models import CardProposal, SelectedFields
from tests.helpers.mdict_fixture import write_synthetic_mdx


def _make_l2_source(dict_id: str, sqlite_path: str, *, with_sense_block: bool = True) -> DictionarySourceConfig:
    selectors = {
        "ipa": ".ipa",
        "pos": ".pos",
        "definition": ".def",
        "definition_translation": ".def_cn",
        "example_block": ".ex",
        "example_text": ".ex_en",
        "example_translation": ".ex_cn",
        "example_audio": "a.ex_aud",
    }
    if with_sense_block:
        selectors["sense_block"] = ".sense"
    return DictionarySourceConfig(
        id=dict_id,
        label=dict_id.upper(),
        tier="L2_CSS",
        trigger_mode="always",
        raw_sqlite_path=sqlite_path,
        selectors=selectors,
    )


def test_l2_parser_assigns_matching_sense_key_per_sense_block() -> None:
    html = """
    <div class="entry">
      <span class="ipa">/ˈrek.ɔːd/</span>
      <div class="sense">
        <span class="pos">n.</span>
        <span class="def">the best achievement in a sport</span>
        <span class="def_cn">纪录</span>
        <div class="ex">
          <span class="ex_en">She broke the world record.</span>
          <span class="ex_cn">她打破了世界纪录。</span>
          <a class="ex_aud" href="sound://ex_1.mp3">play</a>
        </div>
      </div>
      <div class="sense">
        <span class="pos">n.</span>
        <span class="def">a written account of something</span>
        <span class="def_cn">记录；档案</span>
        <div class="ex">
          <span class="ex_en">Keep a record of all expenses.</span>
          <span class="ex_cn">记录所有开支。</span>
        </div>
      </div>
      <div class="sense">
        <span class="pos">n.</span>
        <span class="def">a vinyl disc</span>
        <span class="def_cn">唱片</span>
      </div>
    </div>
    """
    source = _make_l2_source("ldoce", "dummy.sqlite", with_sense_block=True)
    entry = L2CssParser().parse(source, "record", html)

    assert len(entry.definition_items) == 3
    assert len(entry.examples) == 2

    def_keys = [d.sense_key for d in entry.definition_items]
    assert def_keys == ["ldoce:c1:s1", "ldoce:c1:s2", "ldoce:c1:s3"]

    assert entry.examples[0].sense_key == "ldoce:c1:s1"
    assert entry.examples[1].sense_key == "ldoce:c1:s2"


def test_l2_parser_sense_key_isolated_across_homograph_chunks() -> None:
    chunk1 = """
    <div class="sense">
      <span class="pos">n.</span>
      <span class="def">a sports achievement</span>
      <div class="ex"><span class="ex_en">A new record was set.</span></div>
    </div>
    """
    chunk2 = """
    <div class="sense">
      <span class="pos">v.</span>
      <span class="def">to store sound or video</span>
      <div class="ex"><span class="ex_en">They recorded the concert live.</span></div>
    </div>
    """
    source = _make_l2_source("oald", "dummy.sqlite", with_sense_block=True)
    entry = L2CssParser().parse(source, "record", f"{chunk1}{_ENTRY_SEP}{chunk2}")

    assert [d.sense_key for d in entry.definition_items] == ["oald:c1:s1", "oald:c2:s1"]
    assert [e.sense_key for e in entry.examples] == ["oald:c1:s1", "oald:c2:s1"]


def test_l2_parser_without_sense_block_leaves_sense_key_none() -> None:
    html = """
    <div>
      <span class="def">first meaning</span>
      <span class="def">second meaning</span>
      <div class="ex"><span class="ex_en">Unbound example sentence.</span></div>
    </div>
    """
    source = _make_l2_source("flatdict", "dummy.sqlite", with_sense_block=False)
    entry = L2CssParser().parse(source, "record", html)

    assert all(d.sense_key is None for d in entry.definition_items)
    assert all(e.sense_key is None for e in entry.examples)


def test_l1_json_parser_assigns_sense_key_for_senses_and_leaves_top_level_none() -> None:
    doc1 = {
        "word": "run",
        "pos": "verb",
        "senses": [
            {
                "glosses": ["to move swiftly on foot"],
                "translation": "跑",
                "examples": [{"text": "He runs every morning.", "translation": "他每天早上跑步。"}],
            },
            {
                "glosses": ["to manage or operate"],
                "translation": "经营",
                "examples": [{"text": "She runs a small bakery."}],
            },
        ],
        "glossary": ["top-level fallback meaning"],
        "examples": [{"text": "Top-level unbound example."}],
    }
    doc2 = {
        "word": "run",
        "pos": "noun",
        "senses": [
            {
                "glosses": ["an act of running"],
                "examples": [{"text": "Let's go for a run."}],
            }
        ],
    }
    payload = f"{json.dumps(doc1)}{_ENTRY_SEP}{json.dumps(doc2)}"
    entry = L1JsonParser().parse("kaikki", "run", payload)

    by_def = {d.original_text: d.sense_key for d in entry.definition_items}
    assert by_def["to move swiftly on foot"] == "kaikki:c1:s1"
    assert by_def["to manage or operate"] == "kaikki:c1:s2"
    assert by_def["top-level fallback meaning"] is None
    assert by_def["an act of running"] == "kaikki:c2:s1"

    by_ex = {e.text: e.sense_key for e in entry.examples}
    assert by_ex["He runs every morning."] == "kaikki:c1:s1"
    assert by_ex["She runs a small bakery."] == "kaikki:c1:s2"
    assert by_ex["Top-level unbound example."] is None
    assert by_ex["Let's go for a run."] == "kaikki:c2:s1"


@pytest.mark.asyncio
async def test_aggregator_preserves_and_backfills_sense_key_and_supports_legacy_cache(
    tmp_path: Path,
) -> None:
    # Dict 1: flat L2 (no sense_block -> sense_key=None) but has native audio for shared example
    mdx1 = tmp_path / "d1.mdx"
    write_synthetic_mdx(
        mdx1,
        [
            (
                "record",
                '<span class="def">achievement</span>'
                '<div class="ex"><span class="ex_en">She broke the world record.</span>'
                '<a class="ex_aud" href="sound://r1.mp3">a</a></div>',
            )
        ],
    )
    sq1 = tmp_path / "d1.sqlite"
    build_raw_sqlite(mdx1, sq1)

    # Dict 2: L1 JSON with sense_key and same example text (no audio) + second sense example
    jsonl2 = tmp_path / "d2.jsonl"
    jsonl2.write_text(
        json.dumps(
            {
                "word": "record",
                "pos": "n.",
                "senses": [
                    {
                        "glosses": ["best achievement"],
                        "translation": "纪录",
                        "examples": [
                            {
                                "text": "She broke the world record!",
                                "translation": "她打破了世界纪录。",
                            }
                        ],
                    },
                    {
                        "glosses": ["written account"],
                        "translation": "档案",
                        "examples": [{"text": "Keep a written record."}],
                    },
                ],
            }
        )
        + "\n",
        encoding="utf-8",
    )
    sq2 = tmp_path / "d2.sqlite"
    build_l1_json_sqlite(jsonl2, sq2)

    src1 = _make_l2_source("d1", str(sq1), with_sense_block=False)
    src2 = DictionarySourceConfig(
        id="d2",
        label="D2 JSON",
        tier="L1_JSON",
        trigger_mode="always",
        raw_sqlite_path=str(sq2),
    )

    cfg = AppConfig(
        dictionaries=DictionariesConfig.model_validate(
            {
                "en": LanguageDictionariesConfig(
                    sources=[src1, src2],
                    field_priority=FieldPriorityConfig(
                        definition=["d2", "d1"], examples=["d1", "d2"]
                    ),
                )
            }
        )
    )
    cache_repo = DictCacheRepo(tmp_path / "cache.db")
    await cache_repo.init_db()
    agg = DictionaryAggregator(cfg, cache_repo)

    prop = CardProposal(lang="en", selected_fields=SelectedFields(headword="record"))
    enriched = await agg.enrich_proposal(prop, allow_slow_l3=False)

    # Audio-winning example from d1 should inherit sense_key & translation from deduplicated d2 match
    shared = next(ex for ex in enriched.candidates.examples if "world record" in ex.text)
    assert shared.audio_uri == "mdd://d1/r1.mp3"
    assert shared.translation == "她打破了世界纪录。"
    assert shared.sense_key == "d2:c1:s1"

    second = next(ex for ex in enriched.candidates.examples if "written record" in ex.text)
    assert second.sense_key == "d2:c1:s2"

    # Legacy cache payload without `sense_key` must still load cleanly with sense_key=None
    legacy_payload = {
        "dict_id": "d2",
        "tier": "L1_JSON",
        "resolved_key": "legacy",
        "pronunciations": [],
        "definitions": ["old def"],
        "definition_items": [{"id": "d_1", "text": "old def", "source": "d2"}],
        "examples": [{"id": "e_1", "text": "Old cached example.", "source": "d2"}],
        "raw_html_ref": {"dict_id": "d2", "entry_key": "legacy"},
    }
    await cache_repo.set("d2", "legacy", src2.effective_cache_version(), "L1_JSON", legacy_payload)
    prop_legacy = CardProposal(lang="en", selected_fields=SelectedFields(headword="legacy"))
    enriched_legacy = await agg.enrich_proposal(prop_legacy, allow_slow_l3=False)
    assert enriched_legacy.candidates.definition_items[0].sense_key is None
    assert enriched_legacy.candidates.examples[0].sense_key is None
