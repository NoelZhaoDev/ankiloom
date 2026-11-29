from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from ankiloom.cli import app as cli_app
from ankiloom.config import (
    AppConfig,
    DictionariesConfig,
    DictionarySourceConfig,
    FieldPriorityConfig,
    FieldTransformConfig,
    LanguageDictionariesConfig,
    RegexReplaceRule,
    StorageConfig,
)
from ankiloom.db.cache_repo import DictCacheRepo
from ankiloom.dict_engine.aggregator import DictionaryAggregator
from ankiloom.dict_engine.raw_index import build_raw_sqlite
from ankiloom.dict_engine.tier_l1 import L1JsonParser, build_l1_json_sqlite
from ankiloom.dict_engine.tier_l2 import L2CssParser
from ankiloom.models import CardProposal, ProposalMode, ProposalStatus, SelectedFields
from tests.helpers.mdict_fixture import write_synthetic_mdx

runner = CliRunner()


def test_l2_extracts_pos_both_scoped_and_shared_ancestor_with_bilingual_split() -> None:
    """L2 extracts POS from inside sense_block OR nearest preceding DOM node + splits original/translation."""
    html = """
    <div class="entry">
      <div class="head"><span class="pos">noun</span></div>
      <div class="sense">
        <span class="def">the best achievement in a sport</span>
        <span class="def-cn">纪录</span>
      </div>
      <div class="sense">
        <span class="def">a thin plastic disc storing music</span>
        <span class="def-cn">唱片</span>
      </div>
    </div>
    <div class="entry">
      <div class="sense">
        <span class="pos">verb</span>
        <span class="def">to write down or store information</span>
        <span class="def-cn">记录；录制</span>
      </div>
    </div>
    """
    src = DictionarySourceConfig(
        id="bilingual_dict",
        label="双解词典",
        tier="L2_CSS",
        raw_sqlite_path="./unused.sqlite",
        selectors={
            "sense_block": ".sense",
            "pos": ".pos",
            "definition": ".def",
            "definition_translation": ".def-cn",
        },
        field_transforms={
            "pos": FieldTransformConfig(
                regex_rules=[
                    RegexReplaceRule(pattern=r"^noun$", replace="n."),
                    RegexReplaceRule(pattern=r"^verb$", replace="v."),
                ]
            )
        },
    )

    parsed = L2CssParser().parse(src, "record", html)
    assert len(parsed.definition_items) == 3
    assert parsed.definitions == [
        "纪录 — the best achievement in a sport",
        "唱片 — a thin plastic disc storing music",
        "记录；录制 — to write down or store information",
    ]
    assert parsed.definition_items[0].pos == "n."
    assert parsed.definition_items[0].original_text == "the best achievement in a sport"
    assert parsed.definition_items[0].translation == "纪录"

    # Shared ancestor/preceding POS carries across sibling senses
    assert parsed.definition_items[1].pos == "n."
    assert parsed.definition_items[1].translation == "唱片"

    # Inner sense POS overrides cleanly for verb entry
    assert parsed.definition_items[2].pos == "v."
    assert parsed.definition_items[2].original_text == "to write down or store information"
    assert parsed.definition_items[2].translation == "记录；录制"


def test_l1_json_extracts_structured_pos_and_translation(tmp_path: Path) -> None:
    jsonl_path = tmp_path / "std_dict.jsonl"
    jsonl_path.write_text(
        json.dumps(
            {
                "headword": "record",
                "lang": "en",
                "senses": [
                    {
                        "pos": "noun",
                        "definition": "an account kept in permanent form",
                        "translation": "记录，记载",
                    },
                    {
                        "pos": "noun",
                        "definition": "a phonograph disc",
                    },
                ],
            },
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )
    sqlite_path = tmp_path / "std_dict.sqlite"
    assert build_l1_json_sqlite(jsonl_path, sqlite_path) == 1

    raw_payload = jsonl_path.read_text(encoding="utf-8").strip()
    parsed = L1JsonParser().parse("std_dict", "record", raw_payload)
    assert len(parsed.definition_items) == 2
    assert parsed.definition_items[0].pos == "noun"
    assert parsed.definition_items[0].original_text == "an account kept in permanent form"
    assert parsed.definition_items[0].translation == "记录，记载"
    assert parsed.definition_items[1].pos == "noun"
    assert parsed.definition_items[1].original_text == "a phonograph disc"
    assert parsed.definition_items[1].translation is None


@pytest.mark.asyncio
async def test_aggregator_structured_definitions_legacy_cache_fallback_and_ondemand(
    tmp_path: Path,
) -> None:
    mdx_main = tmp_path / "main.mdx"
    mdx_extra = tmp_path / "extra.mdx"
    write_synthetic_mdx(
        mdx_main,
        [
            (
                "record",
                '<div class="entry"><span class="pos">n.</span>'
                '<div class="sense"><span class="def">best achievement</span><span class="cn">纪录</span></div>'
                "</div>",
            )
        ],
    )
    write_synthetic_mdx(
        mdx_extra,
        [
            (
                "record",
                '<div class="sense"><span class="pos">v.</span>'
                '<span class="def">store sound</span><span class="cn">录制</span></div>',
            )
        ],
    )
    main_db = tmp_path / "main.sqlite"
    extra_db = tmp_path / "extra.sqlite"
    build_raw_sqlite(mdx_main, main_db, include_mdd=False)
    build_raw_sqlite(mdx_extra, extra_db, include_mdd=False)

    main_src = DictionarySourceConfig(
        id="main_dict",
        label="主力双解",
        tier="L2_CSS",
        trigger_mode="always",
        raw_sqlite_path=str(main_db),
        selectors={
            "sense_block": ".sense",
            "pos": ".pos",
            "definition": ".def",
            "definition_translation": ".cn",
        },
    )
    legacy_src = DictionarySourceConfig(
        id="legacy_cached",
        label="旧缓存词典",
        tier="L2_CSS",
        trigger_mode="always",
        raw_sqlite_path=str(main_db),
        selectors={"definition": ".def"},
    )
    extra_src = DictionarySourceConfig(
        id="extra_dict",
        label="补充词典",
        tier="L2_CSS",
        trigger_mode="on_demand",
        raw_sqlite_path=str(extra_db),
        selectors={
            "sense_block": ".sense",
            "pos": ".pos",
            "definition": ".def",
            "definition_translation": ".cn",
        },
    )

    cfg = AppConfig(
        storage=StorageConfig(sqlite_dict_cache_db=str(tmp_path / "cache.db")),
        dictionaries=DictionariesConfig(
            {
                "en": LanguageDictionariesConfig(
                    sources=[main_src, legacy_src, extra_src],
                    field_priority=FieldPriorityConfig(
                        definition=["main_dict", "legacy_cached", "extra_dict"]
                    ),
                )
            }
        ),
    )
    cache_repo = DictCacheRepo(cfg.storage.sqlite_dict_cache_db)
    await cache_repo.init_db()

    # Pre-seed a legacy V1.2 cache payload (without `definition_items` field)
    await cache_repo.set(
        legacy_src.id,
        "record",
        legacy_src.effective_cache_version(),
        "L2_CSS",
        {
            "dict_id": legacy_src.id,
            "tier": "L2_CSS",
            "resolved_key": "record",
            "pronunciations": [],
            "definitions": ["档案 — an official written account"],
            "examples": [],
        },
    )

    agg = DictionaryAggregator(cfg, cache_repo)
    proposal = CardProposal(
        mode=ProposalMode.CREATE,
        lang="en",
        status=ProposalStatus.PENDING,
        selected_fields=SelectedFields(headword="record"),
    )
    enriched = await agg.enrich_proposal(proposal, allow_slow_l3=False)

    assert len(enriched.candidates.definition_items) == 2
    d0, d1 = enriched.candidates.definition_items
    assert d0.id == "def_1"
    assert d0.pos == "n."
    assert d0.source_dict == "main_dict"
    assert d0.source_label == "主力双解"
    assert d0.translation == "纪录"
    assert d0.original_text == "best achievement"

    # Legacy cache entry gracefully splits " — " into translation / original_text
    assert d1.id == "def_2"
    assert d1.source_dict == "legacy_cached"
    assert d1.translation == "档案"
    assert d1.original_text == "an official written account"

    # Manual edit is protected on on_demand enrich & remove
    enriched.selected_fields.definition = "人工定制释义"
    res = await agg.enrich_on_demand(enriched, "extra_dict", fields=["definitions"])
    assert res.added_count == 1
    assert res.proposal.selected_fields.definition == "人工定制释义"
    assert len(res.proposal.candidates.definition_items) == 3
    d2 = res.proposal.candidates.definition_items[2]
    assert d2.id == "def_3"
    assert d2.pos == "v."
    assert d2.translation == "录制"
    assert d2.original_text == "store sound"

    removed = agg.remove_on_demand(res.proposal, "extra_dict", fields=["definitions"])
    assert len(removed.candidates.definition_items) == 2
    assert removed.selected_fields.definition == "人工定制释义"


def test_cli_test_parse_reports_pos_selector_hits_and_structured_items(tmp_path: Path) -> None:
    mdx_path = tmp_path / "posdict.mdx"
    write_synthetic_mdx(
        mdx_path,
        [
            (
                "record",
                '<div class="head"><span class="pos">n.</span></div>'
                '<div class="sense"><span class="def">best achievement</span><span class="cn">纪录</span></div>',
            )
        ],
    )
    sqlite_path = tmp_path / "posdict.sqlite"
    build_raw_sqlite(mdx_path, sqlite_path, include_mdd=False)

    cfg_path = tmp_path / "config.local.yaml"
    cfg_path.write_text(
        f"""version: "1.2"
dictionaries:
  en:
    sources:
      - id: posdict
        label: POS词典
        tier: L2_CSS
        raw_sqlite_path: "{sqlite_path.as_posix()}"
        selectors:
          sense_block: ".sense"
          pos: ".pos"
          definition: ".def"
          definition_translation: ".cn"
""",
        encoding="utf-8",
    )

    res = runner.invoke(
        cli_app,
        ["test-parse", "posdict", "record", "--config", str(cfg_path), "--json"],
    )
    assert res.exit_code == 0, res.stdout
    data = json.loads(res.stdout)
    entry = data["results"][0]
    assert entry["selector_hits"]["pos"] == 1
    assert entry["definition_items"][0]["pos"] == "n."
    assert entry["definition_items"][0]["translation"] == "纪录"
    assert entry["definition_items"][0]["original_text"] == "best achievement"


def test_l2_nested_translation_pos_example_exclusion_and_entry_sep_isolation() -> None:
    """Generic L2 guarantees:
    1. Nested translation tags inside <def> and <x> are excluded from original text (zero duplication).
    2. Inline POS and nested examples inside <meaning> are stripped; POS-only header blocks are skipped.
    3. Same-parent POS tags combine under multi_match=join; <hr class="ankiloom-entry-sep"/> isolates POS.
    4. field_transforms.<field>.exclude_selectors strips arbitrary noise nodes declaratively.
    """
    # Case 1: Nested bilingual <chn> inside <def> and <x>
    nested_bilingual_html = """
    <div class="part">
      <pos-g><pos>noun</pos></pos-g>
      <sn-g>
        <def>a round fruit with crisp flesh <chn>苹果</chn></def>
        <x-g-blk>
          <x-wr><x>Peel the apple.<chn>把苹果削皮。</chn></x></x-wr>
        </x-g-blk>
      </sn-g>
    </div>
    """
    ox_like = DictionarySourceConfig(
        id="nested_bilingual",
        tier="L2_CSS",
        raw_sqlite_path="./unused.sqlite",
        selectors={
            "sense_block": "sn-g",
            "pos": "pos-g pos",
            "definition": "def",
            "definition_translation": "def chn",
            "example_block": "x-g-blk",
            "example_text": "x-wr x",
            "example_translation": "x-wr x chn",
        },
    )
    parsed_ox = L2CssParser().parse(ox_like, "apple", nested_bilingual_html)
    assert len(parsed_ox.definition_items) == 1
    assert parsed_ox.definition_items[0].pos == "noun"
    assert parsed_ox.definition_items[0].original_text == "a round fruit with crisp flesh"
    assert parsed_ox.definition_items[0].translation == "苹果"
    assert parsed_ox.definition_items[0].text == "苹果 — a round fruit with crisp flesh"
    assert parsed_ox.examples[0].text == "Peel the apple."
    assert parsed_ox.examples[0].translation == "把苹果削皮。"

    # Case 2: Merged homograph chunks with POS-only header, sibling POS join, inline POS/example, and no-POS entry
    merged_ja_html = (
        '<div class="body">'
        '<mg><meaning><hinshi>〘名〙</hinshi><subpos>スル</subpos></meaning></mg>'
        '<mg><meaning><num>1</num>書きしるすこと。<exg>「―に残す」</exg></meaning></mg>'
        "</div>"
        '\n<hr class="ankiloom-entry-sep"/>\n'
        '<div class="body">'
        '<mg><meaning><hinshi>〘形シク〙</hinshi>いとしい。<exg>「―き人」</exg></meaning></mg>'
        "</div>"
        '\n<hr class="ankiloom-entry-sep"/>\n'
        '<div class="body">'
        '<mg><meaning>川にかける構築物。</meaning></mg>'
        "</div>"
    )
    ja_like = DictionarySourceConfig(
        id="merged_ja",
        tier="L2_CSS",
        raw_sqlite_path="./unused.sqlite",
        selectors={
            "sense_block": "div.body mg",
            "pos": "div.body hinshi, div.body subpos",
            "definition": ":scope > meaning",
            "example_block": ":scope > meaning > exg",
        },
        field_transforms={
            "pos": FieldTransformConfig(multi_match="join", join_with=""),
            "definition": FieldTransformConfig(exclude_selectors=["num"]),
        },
    )
    parsed_ja = L2CssParser().parse(ja_like, "test", merged_ja_html)
    # POS-only header block became empty after stripping POS and was skipped!
    assert len(parsed_ja.definition_items) == 3
    assert parsed_ja.definition_items[0].pos == "〘名〙スル"
    assert parsed_ja.definition_items[0].text == "書きしるすこと。"
    assert parsed_ja.definition_items[1].pos == "〘形シク〙"
    assert parsed_ja.definition_items[1].text == "いとしい。"
    # Entry 3 has no POS -> MUST NOT inherit 〘形シク〙 across <hr class="ankiloom-entry-sep"/>!
    assert parsed_ja.definition_items[2].pos is None
    assert parsed_ja.definition_items[2].text == "川にかける構築物。"
    assert [ex.text for ex in parsed_ja.examples] == ["「―に残す」", "「―き人」"]

