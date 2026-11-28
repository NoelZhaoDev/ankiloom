from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ankiloom.anki.client import AnkiConnectClient, AnkiOfflineError
from ankiloom.anki.mapper import AnkiFieldMapper
from ankiloom.anki.sync_service import AnkiSyncService
from ankiloom.api.app import create_app
from ankiloom.config import (
    AnkiConfig,
    AnkiMappingConfig,
    AppConfig,
    DictionariesConfig,
    DictionarySourceConfig,
    FieldPriorityConfig,
    LanguageDictionariesConfig,
    StorageConfig,
)
from ankiloom.db.cache_repo import DictCacheRepo
from ankiloom.db.workbench_repo import WorkbenchRepo
from ankiloom.dict_engine.aggregator import DictionaryAggregator
from ankiloom.dict_engine.raw_index import build_raw_sqlite
from ankiloom.media.resolver import MediaResolver
from ankiloom.media.tts import TTSService
from ankiloom.models import CardProposal, ProposalMode, ProposalStatus, SelectedFields
from tests.helpers.mdict_fixture import write_synthetic_mdx


class _OfflineAnkiClient(AnkiConnectClient):
    async def version(self) -> int:
        raise AnkiOfflineError("offline")

    async def find_notes(self, query: str) -> list[int]:
        raise AnkiOfflineError("offline")

    async def model_templates(self, model_name: str) -> dict[str, dict[str, str]]:
        raise AnkiOfflineError("offline")

    async def model_styling(self, model_name: str) -> str:
        raise AnkiOfflineError("offline")


class _MockReloomPosAnkiClient(AnkiConnectClient):
    def __init__(self, notes: dict[int, dict[str, Any]]) -> None:
        self.notes = notes
        self.updated_calls: list[tuple[int, dict[str, str]]] = []
        self.cleared_flags: list[list[int]] = []

    async def version(self) -> int:
        return 6

    async def find_notes(self, query: str) -> list[int]:
        if query.startswith("flag:"):
            return list(self.notes.keys())
        return []

    async def notes_info(self, note_ids: list[int]) -> list[dict[str, Any]]:
        return [self.notes[nid] for nid in note_ids if nid in self.notes]

    async def cards_info(self, card_ids: list[int]) -> list[dict[str, Any]]:
        return [{"cardId": cid, "deckName": "Custom::EN"} for cid in card_ids]

    async def update_note_fields(self, note_id: int, fields: dict[str, str]) -> None:
        self.updated_calls.append((note_id, dict(fields)))

    async def clear_card_flags(self, card_ids: list[int]) -> None:
        self.cleared_flags.append(list(card_ids))


def test_selected_fields_pos_default_and_mapping_detection() -> None:
    # Legacy JSON without pos deserializes seamlessly
    legacy = SelectedFields.model_validate({"headword": "record", "definition": "n. 纪录"})
    assert legacy.pos == ""

    # Built-in AnkiLoom_Basic now maps POS by default (V1.5); mappings without POS return False
    default_mapping = AnkiMappingConfig(deck="AnkiLoom::EN")
    assert default_mapping.maps_pos_field() is True

    no_pos_mapping = AnkiMappingConfig(
        deck="Legacy::EN",
        fields={
            "Word": "{{ selected_fields.headword }}",
            "Meaning": "{{ selected_fields.definition }}",
        },
    )
    assert no_pos_mapping.maps_pos_field() is False

    custom_mapping = AnkiMappingConfig(
        deck="Custom::EN",
        note_type="MyVocab",
        fields={
            "Word": "{{ selected_fields.headword }}",
            "POS": "{{ selected_fields.pos }}",
            "Meaning": "{{ selected_fields.definition }}",
        },
        reloom_updatable_fields=["POS", "Meaning"],
    )
    assert custom_mapping.maps_pos_field() is True


@pytest.mark.asyncio
async def test_aggregator_prefills_deduped_pos_and_preserves_manual_edit_on_reaggregate(
    tmp_path: Path,
) -> None:
    mdx = tmp_path / "dict.mdx"
    write_synthetic_mdx(
        mdx,
        [
            (
                "record",
                '<div class="sense"><span class="pos">n.</span><span class="def">achievement</span></div>'
                '<div class="sense"><span class="pos">N.</span><span class="def">vinyl disc</span></div>'
                '<div class="sense"><span class="pos">v.</span><span class="def">capture audio</span></div>',
            )
        ],
    )
    sq = tmp_path / "dict.sqlite"
    build_raw_sqlite(mdx, sq)

    src = DictionarySourceConfig(
        id="d1",
        label="D1",
        tier="L2_CSS",
        trigger_mode="always",
        raw_sqlite_path=str(sq),
        selectors={"sense_block": ".sense", "pos": ".pos", "definition": ".def"},
    )
    cfg = AppConfig(
        dictionaries=DictionariesConfig.model_validate(
            {
                "en": LanguageDictionariesConfig(
                    sources=[src],
                    field_priority=FieldPriorityConfig(definition=["d1"]),
                )
            }
        )
    )
    cache_repo = DictCacheRepo(tmp_path / "cache.db")
    await cache_repo.init_db()
    agg = DictionaryAggregator(cfg, cache_repo)

    prop = CardProposal(lang="en", selected_fields=SelectedFields(headword="record"))
    enriched = await agg.enrich_proposal(prop, allow_slow_l3=False)
    assert enriched.selected_fields.pos == "n. / v."

    # Manual edit must survive reaggregation
    enriched.selected_fields.pos = "vt."
    reagg = await agg.enrich_proposal(enriched, allow_slow_l3=False)
    assert reagg.selected_fields.pos == "vt."


def test_api_pos_patch_preview_template_and_clone_reset(tmp_path: Path) -> None:
    custom_mapping = AnkiMappingConfig(
        deck="Custom::EN",
        note_type="CustomPosModel",
        fields={
            "Word": "{{ selected_fields.headword }}",
            "POS": "{{ selected_fields.pos }}",
            "Meaning": "{{ selected_fields.definition }}",
        },
        reloom_updatable_fields=["POS", "Meaning"],
    )
    cfg = AppConfig(
        storage=StorageConfig(
            sqlite_state_db=str(tmp_path / "wb.db"),
            sqlite_dict_cache_db=str(tmp_path / "cache.db"),
            tts_cache_dir=str(tmp_path / "tts"),
        ),
        anki=AnkiConfig(auto_provision=False, mappings={"en": custom_mapping}),
    )
    app = create_app(cfg, anki_client=_OfflineAnkiClient(cfg.anki))

    with TestClient(app) as client:
        tpl_resp = client.get("/api/anki/preview-template?lang=en")
        assert tpl_resp.status_code == 200
        assert tpl_resp.json()["maps_pos"] is True

        intake = client.post(
            "/api/intake/paste",
            json={"text": "record", "lang": "en", "allow_offline_fallback": True},
        )
        assert intake.status_code == 200
        pid = intake.json()["proposal_ids"][0]

        patch = client.patch(
            f"/api/proposals/{pid}",
            json={"pos": "n.", "definition": "纪录"},
        )
        assert patch.status_code == 200
        assert patch.json()["selected_fields"]["pos"] == "n."

        preview = client.post(
            f"/api/proposals/{pid}/preview-fields",
            json={"pos": "n. / v.", "definition": "纪录"},
        )
        assert preview.status_code == 200
        assert preview.json()["fields"]["POS"] == "n. / v."

        # Clone with reset_selection=True clears pos; reset_selection=False keeps pos
        cloned_reset = client.post(f"/api/proposals/{pid}/clone", json={"reset_selection": True})
        assert cloned_reset.status_code == 200
        assert cloned_reset.json()["selected_fields"]["pos"] == ""

        cloned_keep = client.post(f"/api/proposals/{pid}/clone", json={"reset_selection": False})
        assert cloned_keep.status_code == 200
        assert cloned_keep.json()["selected_fields"]["pos"] == "n."


@pytest.mark.asyncio
async def test_reloom_backfills_and_updates_mapped_pos_field(tmp_path: Path) -> None:
    custom_mapping = AnkiMappingConfig(
        deck="Custom::EN",
        note_type="CustomPosModel",
        dedup_field="Word",
        fields={
            "Word": "{{ selected_fields.headword }}",
            "POS": "{{ selected_fields.pos }}",
            "Meaning": "{{ selected_fields.definition }}",
            "Notes": "{{ raw_row.notes or '' }}",
        },
        reloom_updatable_fields=["POS", "Meaning"],
    )
    cfg = AppConfig(
        storage=StorageConfig(
            sqlite_state_db=str(tmp_path / "wb.db"),
            sqlite_dict_cache_db=str(tmp_path / "cache.db"),
            tts_cache_dir=str(tmp_path / "tts"),
        ),
        anki=AnkiConfig(auto_provision=False, mappings={"en": custom_mapping}),
    )
    repo = WorkbenchRepo(cfg.storage.sqlite_state_db)
    await repo.init_db()
    tts = TTSService(cfg.tts, cfg.storage.tts_cache_dir)
    resolver = MediaResolver(cfg, tts)

    mock_client = _MockReloomPosAnkiClient(
        {
            9001: {
                "noteId": 9001,
                "cards": [8001],
                "tags": ["lang::en"],
                "fields": {
                    "Word": {"value": "record"},
                    "POS": {"value": "n."},
                    "Meaning": {"value": "旧释义"},
                    "Notes": {"value": "手写笔记不可覆盖"},
                },
            }
        }
    )
    sync = AnkiSyncService(cfg, repo, resolver, client=mock_client, mapper=AnkiFieldMapper())

    summary = await sync.pull_flagged_for_reloom()
    assert summary.imported_count == 1
    pulled = await repo.get_proposal(summary.proposal_ids[0])
    assert pulled is not None
    assert pulled.mode == ProposalMode.RELOOM
    assert pulled.selected_fields.pos == "n."
    assert pulled.selected_fields.extra["reloom_original"]["pos"] == "n."

    pulled.selected_fields.pos = "n. / v."
    pulled.selected_fields.definition = "新释义"
    pulled.status = ProposalStatus.APPROVED
    await repo.update_proposal(pulled)

    push = await sync.push_approved()
    assert push.pushed_count == 1
    assert mock_client.updated_calls == [(9001, {"POS": "n. / v.", "Meaning": "新释义"})]
    assert "Notes" not in mock_client.updated_calls[0][1]
    assert mock_client.cleared_flags == [[8001]]
