from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ankiloom.anki.client import AnkiConnectClient
from ankiloom.api.app import create_app
from ankiloom.config import (
    AnkiConfig,
    AppConfig,
    DictionariesConfig,
    DictionarySourceConfig,
    FieldPriorityConfig,
    LanguageDictionariesConfig,
    StorageConfig,
)
from ankiloom.db.cache_repo import DictCacheRepo
from ankiloom.dict_engine.aggregator import DictionaryAggregator
from ankiloom.dict_engine.raw_index import build_raw_sqlite
from ankiloom.dict_engine.tier_l2 import L2CssParser
from ankiloom.models import CardProposal, ProposalMode, ProposalStatus, SelectedFields
from tests.helpers.mdict_fixture import write_synthetic_mdx


def test_l2_infers_uk_us_variant_from_child_img_when_audio_filename_is_opaque() -> None:
    """Variant inference checks child <img src> (e.g. uk_sound.png / us_sound.png) without dict hardcoding."""
    html = """
    <span class="sense-block">
      <sense-head>
        <soundfile><a href="sound://EPD23846.mp3"><img src="uk_sound.png"/></a></soundfile>
        <soundfile><a href="sound://EUS73873.mp3"><img src="us_sound.png"/></a></soundfile>
      </sense-head>
      <span class="sense-body">
        <span class="prongrp">/ˈrek.ɔːd, US -ɚd/</span>
      </span>
    </span>
    """
    src = DictionarySourceConfig(
        id="pron_dict",
        tier="L2_CSS",
        raw_sqlite_path="./unused.sqlite",
        selectors={
            "entry_head": "span.sense-block",
            "ipa": "span.sense-body > span.prongrp",
            "word_audio": "sense-head soundfile a[href^='sound://']",
        },
    )
    parsed = L2CssParser().parse(src, "record", html)
    assert len(parsed.pronunciations) == 2
    assert parsed.pronunciations[0].variant == "uk"
    assert parsed.pronunciations[0].audio_uri == "mdd://pron_dict/epd23846.mp3"
    assert parsed.pronunciations[1].variant == "us"
    assert parsed.pronunciations[1].audio_uri == "mdd://pron_dict/eus73873.mp3"


@pytest.mark.asyncio
async def test_per_module_modes_mixed_always_and_ondemand_and_off(tmp_path: Path) -> None:
    """Mixed-mode dict (def/ex always + ipa/word_audio on_demand) isolates pronunciations until triggered
    and preserves always definitions/examples when on_demand pronunciations are rolled back."""
    mdx_a = tmp_path / "ldoce.mdx"
    mdx_b = tmp_path / "oxford.mdx"
    mdx_c = tmp_path / "pron.mdx"

    write_synthetic_mdx(
        mdx_a,
        [
            (
                "record",
                '<div class="head"><span class="ipa">/ˈrekɔːd $ -ərd/</span>'
                '<a href="sound://bre/rec.mp3">UK</a><a href="sound://ame/rec.mp3">US</a></div>'
                '<div class="sense"><span class="def">LDOCE def</span>'
                '<div class="ex"><span class="en">LDOCE ex.</span></div></div>',
            )
        ],
    )
    write_synthetic_mdx(
        mdx_b,
        [
            (
                "record",
                '<div class="head"><span class="ipa">/ˈrekɔːd/</span>'
                '<a href="sound://record__gb_1.mp3">UK</a>'
                '<span class="ipa">/ˈrekərd/</span><a href="sound://record__us_1.mp3">US</a></div>'
                '<div class="sense"><span class="def">Oxford def</span>'
                '<div class="ex"><span class="en">Oxford ex.</span></div></div>',
            )
        ],
    )
    write_synthetic_mdx(
        mdx_c,
        [
            (
                "record",
                '<div class="head"><span class="ipa">/ˈrek.ɔːd/</span>'
                '<a href="sound://EPD1.mp3"><img src="uk_sound.png"/></a></div>'
                '<div class="sense"><span class="def">Should be off</span></div>',
            )
        ],
    )

    db_a, db_b, db_c = tmp_path / "a.sqlite", tmp_path / "b.sqlite", tmp_path / "c.sqlite"
    build_raw_sqlite(mdx_a, db_a, include_mdd=False)
    build_raw_sqlite(mdx_b, db_b, include_mdd=False)
    build_raw_sqlite(mdx_c, db_c, include_mdd=False)

    sels = {
        "entry_head": ".head",
        "ipa": ".ipa",
        "word_audio": "a[href^='sound://']",
        "sense_block": ".sense",
        "definition": ".def",
        "example_block": ".ex",
        "example_text": ".en",
    }

    cfg = AppConfig(
        storage=StorageConfig(sqlite_dict_cache_db=str(tmp_path / "cache.db")),
        dictionaries=DictionariesConfig(
            {
                "en": LanguageDictionariesConfig(
                    sources=[
                        DictionarySourceConfig(
                            id="ldoce",
                            label="朗文",
                            tier="L2_CSS",
                            trigger_mode="always",
                            raw_sqlite_path=str(db_a),
                            selectors=sels,
                        ),
                        DictionarySourceConfig(
                            id="oxford",
                            label="牛津",
                            tier="L2_CSS",
                            trigger_mode="always",
                            module_modes={
                                "ipa": "on_demand",
                                "word_audio": "on_demand",
                                "definition": "always",
                                "examples": "always",
                            },
                            raw_sqlite_path=str(db_b),
                            selectors=sels,
                        ),
                        DictionarySourceConfig(
                            id="pron",
                            label="发音典",
                            tier="L2_CSS",
                            trigger_mode="always",
                            module_modes={
                                "ipa": "off",
                                "word_audio": "always",
                                "definition": "off",
                                "examples": "off",
                            },
                            raw_sqlite_path=str(db_c),
                            selectors=sels,
                        ),
                    ],
                    field_priority=FieldPriorityConfig(
                        ipa=["ldoce", "oxford"],
                        word_audio=["pron", "ldoce"],
                        definition=["oxford", "ldoce"],
                        examples=["oxford", "ldoce"],
                    ),
                )
            }
        ),
    )

    cache_repo = DictCacheRepo(cfg.storage.sqlite_dict_cache_db)
    await cache_repo.init_db()
    agg = DictionaryAggregator(cfg, cache_repo)

    prop = CardProposal(
        mode=ProposalMode.CREATE,
        lang="en",
        status=ProposalStatus.PENDING,
        selected_fields=SelectedFields(headword="record"),
    )
    enriched = await agg.enrich_proposal(prop, allow_slow_l3=False)

    # 1. Oxford definitions & examples ARE included automatically (and win priority),
    #    while Oxford pronunciations are NOT included yet!
    assert enriched.selected_fields.definition == "Oxford def"
    assert any(d.source_dict == "oxford" for d in enriched.candidates.definition_items)
    assert any(ex.source_dict == "oxford" for ex in enriched.candidates.examples)
    assert all(p.source_dict != "oxford" for p in enriched.candidates.pronunciations)

    # 2. Pron dict has ipa=off, word_audio=always, definition=off -> supplies audio-only candidate & wins word_audio prefill!
    assert enriched.selected_fields.ipa == "/ˈrekɔːd $ -ərd/"  # from ldoce (pron ipa is off)
    assert enriched.selected_fields.word_audio_uri == "mdd://pron/epd1.mp3"  # from pron
    assert all(d.source_dict != "pron" for d in enriched.candidates.definition_items)
    pron_cands = [p for p in enriched.candidates.pronunciations if p.source_dict == "pron"]
    assert len(pron_cands) == 1 and pron_cands[0].value == "" and pron_cands[0].variant == "uk"

    # 3. available_on_demand_dicts exposes ONLY oxford (triggered=False) with available_fields=["pronunciations"]
    assert [opt.id for opt in enriched.available_on_demand_dicts] == ["oxford"]
    assert enriched.available_on_demand_dicts[0].triggered is False
    assert enriched.parser_trace.on_demand_available_fields == {"oxford": ["pronunciations"]}

    # 4. Triggering oxford on-demand (fields=None defaults to its on_demand modules -> pronunciations)
    od_res = await agg.enrich_on_demand(enriched, "oxford")
    assert len(od_res.added_pronunciations) == 2
    assert od_res.added_definitions == []
    assert od_res.added_examples == []
    assert od_res.proposal.available_on_demand_dicts[0].triggered is True

    # 5. Rolling back oxford on-demand removes ONLY oxford pronunciations, keeping its always definitions & examples!
    rolled = agg.remove_on_demand(od_res.proposal, "oxford")
    assert all(p.source_dict != "oxford" for p in rolled.candidates.pronunciations)
    assert any(d.source_dict == "oxford" for d in rolled.candidates.definition_items)
    assert any(ex.source_dict == "oxford" for ex in rolled.candidates.examples)
    assert "oxford" in rolled.parser_trace.sources_used
    assert rolled.available_on_demand_dicts[0].triggered is False


def test_structured_config_update_persists_module_modes_and_per_module_priority(
    tmp_path: Path,
) -> None:
    cfg_path = tmp_path / "config.local.yaml"
    cfg_path.write_text(
        f"""# keep this top comment
version: "1.3"
storage:
  sqlite_state_db: "{(tmp_path / 'wb.db').as_posix()}"
  sqlite_dict_cache_db: "{(tmp_path / 'cache.db').as_posix()}"
  tts_cache_dir: "{(tmp_path / 'tts').as_posix()}"
dictionaries:
  en:
    sources:
      - id: d1
        label: Dict1
        enabled: true
        tier: L2_CSS
        trigger_mode: always
        raw_sqlite_path: "./d1.sqlite"
      - id: d2
        label: Dict2
        enabled: true
        tier: L2_CSS
        trigger_mode: always
        raw_sqlite_path: "./d2.sqlite"
    field_priority:
      ipa: ["d1", "d2"]
      word_audio: ["d1", "d2"]
      definition: ["d1", "d2"]
      examples: ["d1", "d2"]
""",
        encoding="utf-8",
    )

    offline_anki = AnkiConnectClient(AnkiConfig(connect_url="http://127.0.0.1:1", timeout_sec=0.1))
    app = create_app(config_path=cfg_path, anki_client=offline_anki)
    with TestClient(app) as client:
        cur = client.get("/api/config").json()
        d2 = next(s for s in cur["dictionaries"]["en"]["sources"] if s["id"] == "d2")
        d2["module_modes"] = {
            "ipa": "on_demand",
            "word_audio": "off",
            "definition": "always",
            "examples": "always",
        }
        cur["dictionaries"]["en"]["field_priority"]["definition"] = ["d2", "d1"]

        resp = client.put("/api/config", json={"dictionaries": cur["dictionaries"]})
        assert resp.status_code == 200
        saved = resp.json()
        assert saved["dictionaries"]["en"]["field_priority"]["definition"] == ["d2", "d1"]
        assert saved["dictionaries"]["en"]["field_priority"]["ipa"] == ["d1", "d2"]
        saved_d2 = next(s for s in saved["dictionaries"]["en"]["sources"] if s["id"] == "d2")
        assert saved_d2["module_modes"]["ipa"] == "on_demand"
        assert saved_d2["module_modes"]["word_audio"] == "off"

        raw_disk = cfg_path.read_text(encoding="utf-8")
        assert "# keep this top comment" in raw_disk
        assert "module_modes:" in raw_disk
