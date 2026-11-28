from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from ankiloom.anki.client import AnkiConnectClient, AnkiOfflineError
from ankiloom.anki.mapper import AnkiFieldMapper
from ankiloom.anki.sync_service import AnkiSyncService
from ankiloom.api.app import create_app
from ankiloom.config import (
    DEFAULT_ANKI_FIELDS,
    DEFAULT_RELOOM_UPDATABLE_FIELDS,
    AnkiConfig,
    AnkiMappingConfig,
    AppConfig,
    EditableExtraFieldConfig,
    StorageConfig,
)
from ankiloom.config_manager import ConfigManager
from ankiloom.db.workbench_repo import WorkbenchRepo
from ankiloom.media.resolver import MediaResolver
from ankiloom.media.tts import TTSService
from ankiloom.models import CardProposal, ProposalMode, ProposalStatus, SelectedFields


class _OfflineAnkiClient(AnkiConnectClient):
    async def version(self) -> int:
        raise AnkiOfflineError("offline")

    async def find_notes(self, query: str) -> list[int]:
        raise AnkiOfflineError("offline")

    async def model_templates(self, model_name: str) -> dict[str, dict[str, str]]:
        raise AnkiOfflineError("offline")

    async def model_styling(self, model_name: str) -> str:
        raise AnkiOfflineError("offline")


class _MockReloomExtraAnkiClient(AnkiConnectClient):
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
        return [{"cardId": cid, "deckName": "AnkiLoom::EN"} for cid in card_ids]

    async def update_note_fields(self, note_id: int, fields: dict[str, str]) -> None:
        self.updated_calls.append((note_id, dict(fields)))

    async def clear_card_flags(self, card_ids: list[int]) -> None:
        self.cleared_flags.append(list(card_ids))


def test_editable_extra_field_validation_and_anki_field_resolution() -> None:
    # Default mapping has empty editable_extra_fields and still excludes Notes from reloom whitelist
    default_map = AnkiMappingConfig(deck="AnkiLoom::EN")
    assert default_map.editable_extra_fields == []
    assert "Notes" not in DEFAULT_RELOOM_UPDATABLE_FIELDS
    assert "Notes" not in default_map.reloom_updatable_fields

    # Reserved key `reloom_original` must be rejected
    with pytest.raises(ValidationError):
        EditableExtraFieldConfig(key="reloom_original")

    # Invalid identifier rejected
    with pytest.raises(ValidationError):
        EditableExtraFieldConfig(key="bad-key!")

    # Duplicate keys rejected
    with pytest.raises(ValidationError):
        AnkiMappingConfig(
            deck="AnkiLoom::EN",
            editable_extra_fields=[
                EditableExtraFieldConfig(key="notes", label="笔记"),
                EditableExtraFieldConfig(key="notes", label="重复"),
            ],
        )

    # Auto-resolution from Jinja2 fields mapping
    mapping = AnkiMappingConfig(
        deck="AnkiLoom::EN",
        fields={
            **DEFAULT_ANKI_FIELDS,
            "Etymology": "{{ selected_fields.extra.etymology or '' }}",
        },
        editable_extra_fields=[
            EditableExtraFieldConfig(key="notes", label="个人笔记"),
            EditableExtraFieldConfig(key="etymology", label="词源"),
        ],
    )
    assert mapping.resolve_anki_field_for_extra(mapping.editable_extra_fields[0]) == "Notes"
    assert mapping.resolve_anki_field_for_extra(mapping.editable_extra_fields[1]) == "Etymology"
    assert mapping.is_extra_field_reloom_updatable(mapping.editable_extra_fields[0]) is False


def test_default_notes_template_backward_compatible_and_supports_extra_override() -> None:
    mapper = AnkiFieldMapper()
    mapping = AnkiMappingConfig(deck="AnkiLoom::EN")

    # Case 1: No extra.notes -> falls back to raw_row.notes -> proposal.context_hint (V1.2/V1.3 parity)
    p_hint = CardProposal(
        lang="en",
        context_hint="来自经济学人",
        selected_fields=SelectedFields(headword="record", definition="纪录"),
    )
    rendered_hint = mapper.render_fields(p_hint, mapping)
    assert rendered_hint["Notes"] == "来自经济学人"

    p_raw = CardProposal(
        lang="en",
        context_hint="次优先",
        raw_row={"notes": "Excel 备注"},
        selected_fields=SelectedFields(headword="record", definition="纪录"),
    )
    rendered_raw = mapper.render_fields(p_raw, mapping)
    assert rendered_raw["Notes"] == "Excel 备注"

    # Case 2: Workbench extra.notes wins when populated
    p_extra = CardProposal(
        lang="en",
        context_hint="原始语境",
        raw_row={"notes": "Excel 备注"},
        selected_fields=SelectedFields(
            headword="record",
            definition="纪录",
            extra={"notes": "工作台手写助记"},
        ),
    )
    rendered_extra = mapper.render_fields(p_extra, mapping)
    assert rendered_extra["Notes"] == "工作台手写助记"


def test_api_extra_patch_reserved_guard_preview_and_clone_reset(tmp_path: Path) -> None:
    mapping = AnkiMappingConfig(
        deck="AnkiLoom::EN",
        fields={
            **DEFAULT_ANKI_FIELDS,
            "Etymology": "{{ selected_fields.extra.etymology or '' }}",
        },
        editable_extra_fields=[
            EditableExtraFieldConfig(key="notes", label="笔记"),
            EditableExtraFieldConfig(key="etymology", label="词源"),
        ],
    )
    cfg = AppConfig(
        storage=StorageConfig(
            sqlite_state_db=str(tmp_path / "wb.db"),
            sqlite_dict_cache_db=str(tmp_path / "cache.db"),
            tts_cache_dir=str(tmp_path / "tts"),
        ),
        anki=AnkiConfig(auto_provision=False, mappings={"en": mapping}),
    )
    app = create_app(cfg, anki_client=_OfflineAnkiClient(cfg.anki))

    with TestClient(app) as client:
        # /api/config exposes editable_extra_fields cleanly
        cfg_resp = client.get("/api/config")
        assert cfg_resp.status_code == 200
        en_map = cfg_resp.json()["anki"]["mappings"]["en"]
        assert [f["key"] for f in en_map["editable_extra_fields"]] == ["notes", "etymology"]

        intake = client.post(
            "/api/intake/paste",
            json={"text": "record", "lang": "en", "allow_offline_fallback": True},
        )
        pid = intake.json()["proposal_ids"][0]

        # PATCH stores extra fields while ignoring reserved reloom_original injection
        patch = client.patch(
            f"/api/proposals/{pid}",
            json={
                "definition": "纪录",
                "extra": {
                    "notes": "我的笔记",
                    "etymology": "re- + cor (heart)",
                    "reloom_original": {"tampered": True},
                },
            },
        )
        assert patch.status_code == 200
        extra_out = patch.json()["selected_fields"]["extra"]
        assert extra_out["notes"] == "我的笔记"
        assert extra_out["etymology"] == "re- + cor (heart)"
        assert "reloom_original" not in extra_out

        # Live preview renders overridden extra fields
        preview = client.post(
            f"/api/proposals/{pid}/preview-fields",
            json={
                "definition": "纪录",
                "extra": {"notes": "预览中实时笔记", "etymology": "拉丁语词源"},
            },
        )
        assert preview.status_code == 200
        assert preview.json()["fields"]["Notes"] == "预览中实时笔记"
        assert preview.json()["fields"]["Etymology"] == "拉丁语词源"

        # Clone with reset_selection=True clears editable extra fields; False preserves them
        cloned_reset = client.post(f"/api/proposals/{pid}/clone", json={"reset_selection": True})
        assert cloned_reset.status_code == 200
        assert "notes" not in cloned_reset.json()["selected_fields"]["extra"]
        assert "etymology" not in cloned_reset.json()["selected_fields"]["extra"]

        cloned_keep = client.post(f"/api/proposals/{pid}/clone", json={"reset_selection": False})
        assert cloned_keep.status_code == 200
        assert cloned_keep.json()["selected_fields"]["extra"]["notes"] == "我的笔记"


@pytest.mark.asyncio
async def test_reloom_default_protects_notes_and_opt_in_whitelist_backfills_safely(
    tmp_path: Path,
) -> None:
    # 1. Default whitelist (Notes NOT in reloom_updatable_fields): backfill for read-only display, NEVER overwrite Anki
    protected_mapping = AnkiMappingConfig(
        deck="AnkiLoom::EN",
        fields={**DEFAULT_ANKI_FIELDS},
        editable_extra_fields=[EditableExtraFieldConfig(key="notes", label="笔记")],
    )
    cfg1 = AppConfig(
        storage=StorageConfig(
            sqlite_state_db=str(tmp_path / "wb1.db"),
            sqlite_dict_cache_db=str(tmp_path / "cache1.db"),
            tts_cache_dir=str(tmp_path / "tts1"),
        ),
        anki=AnkiConfig(auto_provision=False, mappings={"en": protected_mapping}),
    )
    repo1 = WorkbenchRepo(cfg1.storage.sqlite_state_db)
    await repo1.init_db()
    mock1 = _MockReloomExtraAnkiClient(
        {
            7001: {
                "noteId": 7001,
                "cards": [6001],
                "tags": ["lang::en"],
                "fields": {
                    "Word": {"value": "record"},
                    "IPA": {"value": "/old/"},
                    "Meaning": {"value": "旧释义"},
                    "Notes": {"value": "珍贵手写历史笔记"},
                },
            }
        }
    )
    sync1 = AnkiSyncService(
        cfg1,
        repo1,
        MediaResolver(cfg1, TTSService(cfg1.tts, cfg1.storage.tts_cache_dir)),
        client=mock1,
    )
    pulled1 = await sync1.pull_flagged_for_reloom()
    p1 = await repo1.get_proposal(pulled1.proposal_ids[0])
    assert p1 is not None
    assert p1.selected_fields.extra["notes"] == "珍贵手写历史笔记"
    assert p1.selected_fields.extra["reloom_original"]["extra"]["notes"] == "珍贵手写历史笔记"

    # Even if extra.notes is mutated, Notes is strictly excluded by reloom_updatable_fields
    p1.selected_fields.definition = "新释义"
    p1.selected_fields.extra["notes"] = "试图修改"
    p1.status = ProposalStatus.APPROVED
    await repo1.update_proposal(p1)

    res1 = await sync1.push_approved()
    assert res1.pushed_count == 1
    sent1 = mock1.updated_calls[0][1]
    assert sent1["Meaning"] == "新释义"
    assert "Notes" not in sent1

    # 2. Opt-in whitelist (Notes explicitly in reloom_updatable_fields): backfill + incremental edit pushes updated Notes
    opt_in_mapping = AnkiMappingConfig(
        deck="AnkiLoom::EN",
        fields={**DEFAULT_ANKI_FIELDS},
        reloom_updatable_fields=[*DEFAULT_RELOOM_UPDATABLE_FIELDS, "Notes"],
        editable_extra_fields=[EditableExtraFieldConfig(key="notes", label="笔记")],
    )
    cfg2 = AppConfig(
        storage=StorageConfig(
            sqlite_state_db=str(tmp_path / "wb2.db"),
            sqlite_dict_cache_db=str(tmp_path / "cache2.db"),
            tts_cache_dir=str(tmp_path / "tts2"),
        ),
        anki=AnkiConfig(auto_provision=False, mappings={"en": opt_in_mapping}),
    )
    repo2 = WorkbenchRepo(cfg2.storage.sqlite_state_db)
    await repo2.init_db()
    mock2 = _MockReloomExtraAnkiClient(
        {
            7002: {
                "noteId": 7002,
                "cards": [6002],
                "tags": ["lang::en"],
                "fields": {
                    "Word": {"value": "record"},
                    "IPA": {"value": "/old/"},
                    "Meaning": {"value": "旧释义"},
                    "Notes": {"value": "旧笔记"},
                },
            }
        }
    )
    sync2 = AnkiSyncService(
        cfg2,
        repo2,
        MediaResolver(cfg2, TTSService(cfg2.tts, cfg2.storage.tts_cache_dir)),
        client=mock2,
    )
    pulled2 = await sync2.pull_flagged_for_reloom()
    p2 = await repo2.get_proposal(pulled2.proposal_ids[0])
    assert p2 is not None
    assert p2.selected_fields.extra["notes"] == "旧笔记"

    # Incremental edit based on backfilled text
    p2.selected_fields.extra["notes"] = p2.selected_fields.extra["notes"] + " + 新增助记"
    p2.status = ProposalStatus.APPROVED
    await repo2.update_proposal(p2)
    res2 = await sync2.push_approved()
    assert res2.pushed_count == 1
    assert mock2.updated_calls[0][1]["Notes"] == "旧笔记 + 新增助记"

    # 3. Secondary anti-empty-overwrite guard: if a reloom proposal was pulled BEFORE enabling
    # editable_extra_fields (so extra["notes"] was never initialized), pushing must NOT wipe Anki Notes
    stale_proposal = CardProposal(
        mode=ProposalMode.RELOOM,
        lang="en",
        status=ProposalStatus.APPROVED,
        anki_note_id=7002,
        anki_card_ids=[6002],
        selected_fields=SelectedFields(
            headword="record",
            definition="更新释义",
            extra={},  # `notes` key absent -> uninitialized
        ),
    )
    await repo2.create_proposal(stale_proposal)
    mock2.updated_calls.clear()
    res3 = await sync2.push_approved()
    assert res3.pushed_count == 1
    assert "Notes" not in mock2.updated_calls[0][1]
    assert mock2.updated_calls[0][1]["Meaning"] == "更新释义"


@pytest.mark.asyncio
async def test_config_manager_structured_update_preserves_editable_extra_fields(
    tmp_path: Path,
) -> None:
    cfg_file = tmp_path / "config.local.yaml"
    cfg_file.write_text(
        """# Custom comment preserved
version: "1.2"
anki:
  mappings:
    en:
      deck: "AnkiLoom::EN"
      note_type: "AnkiLoom_Basic"
      dedup_field: "Word"
      dedup_mode: "strict"
      editable_extra_fields:
        - key: "notes"
          label: "个人笔记"
          multiline: true
""",
        encoding="utf-8",
    )
    mgr = ConfigManager(cfg_file, read_path=cfg_file)
    cur = await mgr.save_raw_yaml(cfg_file.read_text(encoding="utf-8"))
    updated = await mgr.save_structured_update(
        {"anki": {"mappings": {"en": {"dedup_mode": "warn"}}}},
        current_config=cur,
    )
    assert updated.anki.mappings["en"].dedup_mode == "warn"
    assert len(updated.anki.mappings["en"].editable_extra_fields) == 1
    assert updated.anki.mappings["en"].editable_extra_fields[0].key == "notes"
    assert "# Custom comment preserved" in cfg_file.read_text(encoding="utf-8")
