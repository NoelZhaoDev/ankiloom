from __future__ import annotations

from pathlib import Path

import httpx
import pytest
from pydantic import ValidationError

from ankiloom.anki.client import AnkiConnectClient
from ankiloom.api.app import create_app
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
from ankiloom.db.connection import open_sqlite_sync
from ankiloom.dict_engine.aggregator import DictionaryAggregator
from ankiloom.dict_engine.raw_index import RAW_INDEX_SCHEMA
from ankiloom.dict_engine.tier_l2 import L2CssParser
from ankiloom.models import CardProposal, SelectedFields, utc_now_iso


def _make_raw_sqlite(db_path: Path, entries: dict[str, str]) -> None:
    with open_sqlite_sync(db_path, read_only=False) as conn:
        conn.executescript(RAW_INDEX_SCHEMA)
        conn.executemany(
            "INSERT INTO entries (key, key_lower, html) VALUES (?, ?, ?)",
            [(k, k.lower(), v) for k, v in entries.items()],
        )
        conn.executemany(
            "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
            [("entry_count", str(len(entries))), ("built_at", utc_now_iso())],
        )
        conn.commit()


def test_field_transforms_join_regex_and_inherit_previous() -> None:
    # 1. Japanese multi-selector join (e.g. accent + kanji headword merged cleanly)
    ja_html = """
    <span class="head">
      <maccentaudiog>にほんご [0]</maccentaudiog>
      <headword class="hyoki">【日本語】</headword>
      <a href="sound://ja/nihongo.mp3">Play</a>
    </span>
    """
    ja_src = DictionarySourceConfig(
        id="ja_sample",
        tier="L2_CSS",
        raw_sqlite_path="unused.sqlite",
        selectors={
            "entry_head": "span.head",
            "ipa": "maccentaudiog, headword.hyoki",
            "word_audio": "a[href^='sound://']",
        },
        field_transforms={
            "ipa": FieldTransformConfig(multi_match="join", join_with=" "),
        },
    )
    ja_parsed = L2CssParser().parse(ja_src, "にほんご", ja_html)
    assert len(ja_parsed.pronunciations) == 1
    assert ja_parsed.pronunciations[0].value == "にほんご [0] 【日本語】"
    assert ja_parsed.pronunciations[0].audio_uri == "mdd://ja_sample/ja/nihongo.mp3"

    # 2. Pseudo-element slash wrapping via YAML regex_rules + inherit_previous across homograph scopes
    en_html = """
    <div class="block">
      <span class="ipa">ˈrek.ɔːd</span>
      <a href="sound://uk/record_1.mp3">UK</a>
    </div>
    <div class="block">
      <a href="sound://us/record_2.mp3">US</a>
    </div>
    """
    en_src = DictionarySourceConfig(
        id="pron_sample",
        tier="L2_CSS",
        raw_sqlite_path="unused.sqlite",
        selectors={
            "entry_head": "div.block",
            "ipa": "span.ipa",
            "word_audio": "a[href^='sound://']",
        },
        field_transforms={
            "ipa": FieldTransformConfig(
                inherit_previous=True,
                regex_rules=[
                    RegexReplaceRule(pattern=r"^(?!/)(.+?)(?<!/)$", replace=r"/\1/"),
                ],
            )
        },
    )
    en_parsed = L2CssParser().parse(en_src, "record", en_html)
    assert [(p.variant, p.value, p.audio_uri) for p in en_parsed.pronunciations] == [
        ("uk", "/ˈrek.ɔːd/", "mdd://pron_sample/uk/record_1.mp3"),
        ("us", "/ˈrek.ɔːd/", "mdd://pron_sample/us/record_2.mp3"),
    ]

    # 3. 1-to-1 pairing when a single scope has 2 IPAs and 2 audios (UK & US)
    pair_html = """
    <div class="head">
      <span class="ipa">/ˈʃedʒ.uːl/</span>
      <span class="ipa">/ˈskedʒ.uːl/</span>
      <a href="sound://uk/sched_uk.mp3">UK</a>
      <a href="sound://us/sched_us.mp3">US</a>
    </div>
    """
    pair_src = DictionarySourceConfig(
        id="pair_sample",
        tier="L2_CSS",
        raw_sqlite_path="unused.sqlite",
        selectors={
            "entry_head": "div.head",
            "ipa": "span.ipa",
            "word_audio": "a[href^='sound://']",
        },
    )
    pair_parsed = L2CssParser().parse(pair_src, "schedule", pair_html)
    assert [(p.variant, p.value, p.audio_uri) for p in pair_parsed.pronunciations] == [
        ("uk", "/ˈʃedʒ.uːl/", "mdd://pair_sample/uk/sched_uk.mp3"),
        ("us", "/ˈskedʒ.uːl/", "mdd://pair_sample/us/sched_us.mp3"),
    ]


def test_invalid_regex_in_field_transform_rejected_by_schema() -> None:
    with pytest.raises(ValidationError, match="Invalid regex pattern"):
        RegexReplaceRule(pattern="[unclosed", replace="")


@pytest.mark.asyncio
async def test_config_selector_change_auto_invalidates_only_changed_dict_and_reaggregates(
    tmp_path: Path,
) -> None:
    db_a = tmp_path / "dict_a.sqlite"
    db_b = tmp_path / "dict_b.sqlite"
    _make_raw_sqlite(
        db_a,
        {
            "apple": (
                '<div class="head"><span class="ipa-v1">æp.əl</span>'
                '<span class="ipa-v2">ˈæp.əl</span></div>'
                '<div class="sense"><span class="def">苹果</span></div>'
            )
        },
    )
    _make_raw_sqlite(
        db_b,
        {
            "apple": '<div class="sense"><span class="def">a round fruit</span></div>',
        },
    )

    cfg_yaml = tmp_path / "config.local.yaml"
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
                            id="dict_a",
                            label="Dict A",
                            tier="L2_CSS",
                            trigger_mode="always",
                            raw_sqlite_path=str(db_a),
                            selectors={
                                "entry_head": "div.head",
                                "ipa": "span.ipa-v1",
                                "sense_block": "div.sense",
                                "definition": "span.def",
                            },
                        ),
                        DictionarySourceConfig(
                            id="dict_b",
                            label="Dict B",
                            tier="L2_CSS",
                            trigger_mode="always",
                            raw_sqlite_path=str(db_b),
                            selectors={
                                "sense_block": "div.sense",
                                "definition": "span.def",
                            },
                        ),
                    ],
                    field_priority=FieldPriorityConfig(
                        ipa=["dict_a", "dict_b"],
                        definition=["dict_a", "dict_b"],
                    ),
                )
            }
        ),
    )

    def online_anki(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"result": [], "error": None})

    app = create_app(
        cfg,
        config_path=cfg_yaml,
        anki_client=AnkiConnectClient(
            cfg.anki, http_client=httpx.AsyncClient(transport=httpx.MockTransport(online_anki))
        ),
    )
    await app.state.container.workbench_repo.init_db()
    await app.state.container.cache_repo.init_db()

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        intake = await client.post("/api/intake/paste", json={"text": "apple"})
        pid = intake.json()["proposal_ids"][0]

        first = await client.get(f"/api/proposals/{pid}")
        assert first.status_code == 200
        assert first.json()["candidates"]["pronunciations"][0]["value"] == "æp.əl"

        # User edits definition manually -> must NOT be overwritten by reaggregate
        custom_def = "用户手改释义"
        await client.patch(f"/api/proposals/{pid}", json={"definition": custom_def})

        # Update dict_a selector + add slash regex via raw YAML WITHOUT bumping parser_version
        raw_yaml_updated = f"""version: "1.1"
storage:
  sqlite_state_db: "{tmp_path / 'wb.db'}"
  sqlite_dict_cache_db: "{tmp_path / 'cache.db'}"
  tts_cache_dir: "{tmp_path / 'tts'}"
  local_media_dir: "{tmp_path / 'media'}"
dictionaries:
  en:
    sources:
      - id: "dict_a"
        label: "Dict A"
        enabled: true
        tier: "L2_CSS"
        trigger_mode: "always"
        raw_sqlite_path: "{db_a}"
        parser_version: "1.0.0"
        selectors:
          entry_head: "div.head"
          ipa: "span.ipa-v2"
          sense_block: "div.sense"
          definition: "span.def"
        field_transforms:
          ipa:
            regex_rules:
              - pattern: "^(?!/)(.+?)(?<!/)$"
                replace: "/\\\\1/"
      - id: "dict_b"
        label: "Dict B"
        enabled: true
        tier: "L2_CSS"
        trigger_mode: "always"
        raw_sqlite_path: "{db_b}"
        parser_version: "1.0.0"
        selectors:
          sense_block: "div.sense"
          definition: "span.def"
    field_priority:
      ipa: ["dict_a", "dict_b"]
      definition: ["dict_a", "dict_b"]
"""
        put_res = await client.put("/api/config/raw", json={"content": raw_yaml_updated})
        assert put_res.status_code == 200

        # dict_b cache entry must STILL exist in dict_cache.db (never wiped!)
        dict_b_src = app.state.container.config.dictionaries.get_source("dict_b", lang="en")
        assert dict_b_src is not None
        assert (
            await app.state.container.cache_repo.get(
                "dict_b", "apple", dict_b_src.effective_cache_version()
            )
            is not None
        )

        # Reaggregate reflects new selector + regex immediately while preserving user's definition
        reagg = await client.get(f"/api/proposals/{pid}?reaggregate=true")
        assert reagg.status_code == 200
        data = reagg.json()
        assert data["candidates"]["pronunciations"][0]["value"] == "/ˈæp.əl/"
        assert data["selected_fields"]["definition"] == custom_def


@pytest.mark.asyncio
async def test_aggregator_example_sort_mode_interleave(tmp_path: Path) -> None:
    db_a = tmp_path / "a.sqlite"
    db_b = tmp_path / "b.sqlite"
    _make_raw_sqlite(
        db_a,
        {
            "run": (
                '<div class="s"><div class="e">A1</div><div class="e">A2</div><div class="e">A3</div></div>'
            )
        },
    )
    _make_raw_sqlite(
        db_b,
        {
            "run": '<div class="s"><div class="e">B1</div><div class="e">B2</div></div>',
        },
    )

    cfg = AppConfig(
        dictionaries=DictionariesConfig(
            {
                "en": LanguageDictionariesConfig(
                    example_sort_mode="interleave",
                    sources=[
                        DictionarySourceConfig(
                            id="a",
                            tier="L2_CSS",
                            raw_sqlite_path=str(db_a),
                            selectors={"sense_block": "div.s", "example_block": "div.e"},
                        ),
                        DictionarySourceConfig(
                            id="b",
                            tier="L2_CSS",
                            raw_sqlite_path=str(db_b),
                            selectors={"sense_block": "div.s", "example_block": "div.e"},
                        ),
                    ],
                    field_priority=FieldPriorityConfig(examples=["a", "b"]),
                )
            }
        )
    )
    cache = DictCacheRepo(tmp_path / "cache.db")
    await cache.init_db()
    agg = DictionaryAggregator(cfg, cache)
    p = CardProposal(lang="en", selected_fields=SelectedFields(headword="run"))
    enriched = await agg.enrich_proposal(p)
    assert [e.text for e in enriched.candidates.examples] == ["A1", "B1", "A2", "B2", "A3"]
