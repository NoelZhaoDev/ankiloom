from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from ankiloom.anki.client import AnkiConnectClient, AnkiOfflineError
from ankiloom.anki.sync_service import AnkiSyncService
from ankiloom.api.app import create_app
from ankiloom.config import (
    AnkiConfig,
    AnkiMappingConfig,
    AppConfig,
    DictionariesConfig,
    DictionarySourceConfig,
    LanguageDictionariesConfig,
    StorageConfig,
)
from ankiloom.db.workbench_repo import WorkbenchRepo
from ankiloom.dict_engine.raw_index import build_raw_sqlite
from ankiloom.intake.importer import IntakeService
from ankiloom.media.resolver import MediaResolver
from ankiloom.media.tts import TTSService
from ankiloom.models import (
    CardProposal,
    ProposalMode,
    ProposalStatus,
    SelectedFields,
)
from tests.helpers.mdict_fixture import write_synthetic_mdx


class MultiCardFakeAnkiServer:
    """In-memory AnkiConnect mock honoring `options.allowDuplicate` and arbitrary field names."""

    def __init__(self) -> None:
        self.decks: set[str] = {"AnkiLoom::EN", "Custom::UID"}
        self.models: dict[str, list[str]] = {
            "AnkiLoom_Basic": ["Word", "IPA", "WordAudio", "Meaning", "Sentence", "SentenceTrans", "SentenceAudio", "Notes"],
            "UIDNote": ["UID", "Expression", "IPA", "Meaning", "Sentence", "Notes"],
        }
        self.notes: dict[int, dict[str, Any]] = {}
        self.cards: dict[int, dict[str, Any]] = {}
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self._next_nid = 2000
        self._next_cid = 6000

    def seed_note(
        self,
        *,
        deck_name: str,
        model_name: str,
        fields: dict[str, str],
        tags: list[str] | None = None,
        flags: int = 0,
    ) -> tuple[int, int]:
        nid = self._next_nid
        cid = self._next_cid
        self._next_nid += 1
        self._next_cid += 1
        self.notes[nid] = {
            "noteId": nid,
            "modelName": model_name,
            "tags": list(tags or []),
            "fields": {k: {"value": v, "order": i} for i, (k, v) in enumerate(fields.items())},
            "cards": [cid],
        }
        self.cards[cid] = {
            "cardId": cid,
            "note": nid,
            "deckName": deck_name,
            "flags": flags,
        }
        return nid, cid

    def handler(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        action = body["action"]
        params = body.get("params") or {}
        self.calls.append((action, params))

        if action == "version":
            return httpx.Response(200, json={"result": 6, "error": None})
        if action == "deckNames":
            return httpx.Response(200, json={"result": sorted(self.decks), "error": None})
        if action == "modelNames":
            return httpx.Response(200, json={"result": sorted(self.models.keys()), "error": None})
        if action == "storeMediaFile":
            return httpx.Response(200, json={"result": params["filename"], "error": None})
        if action == "addNote":
            note = params["note"]
            allow_dup = bool((note.get("options") or {}).get("allowDuplicate", False))
            first_val = next(iter(note["fields"].values()), "")
            if not allow_dup:
                for existing in self.notes.values():
                    existing_first = next(iter(existing["fields"].values()))["value"]
                    if existing_first.lower() == first_val.lower():
                        return httpx.Response(
                            200,
                            json={"result": None, "error": "cannot create note because it is a duplicate"},
                        )
            nid, _ = self.seed_note(
                deck_name=note["deckName"],
                model_name=note["modelName"],
                fields=note["fields"],
                tags=note.get("tags") or [],
            )
            return httpx.Response(200, json={"result": nid, "error": None})
        if action == "findNotes":
            q = params["query"]
            matched: list[int] = []
            if q.startswith("flag:"):
                flag_val = int(q.split(":")[1])
                for nid, n in self.notes.items():
                    if any((self.cards[cid]["flags"] & 0x7) == flag_val for cid in n["cards"]):
                        matched.append(nid)
            else:
                for nid, n in self.notes.items():
                    for fname, fobj in n["fields"].items():
                        val = fobj.get("value", "")
                        if val and f'{fname}:"{val}"'.lower() in q.lower():
                            matched.append(nid)
                            break
            return httpx.Response(200, json={"result": matched, "error": None})
        if action == "notesInfo":
            return httpx.Response(
                200,
                json={"result": [self.notes[nid] for nid in params["notes"] if nid in self.notes], "error": None},
            )
        if action == "cardsInfo":
            return httpx.Response(
                200,
                json={"result": [self.cards[cid] for cid in params["cards"] if cid in self.cards], "error": None},
            )
        if action == "updateNoteFields":
            note_payload = params["note"]
            nid = note_payload["id"]
            for k, v in note_payload["fields"].items():
                self.notes[nid]["fields"][k] = {"value": v, "order": 0}
            return httpx.Response(200, json={"result": None, "error": None})
        if action == "setSpecificValueOfCard":
            cid = params["card"]
            for k, v in zip(params["keys"], params["newValues"], strict=True):
                if k == "flags":
                    self.cards[cid]["flags"] = int(v)
            return httpx.Response(200, json={"result": [True], "error": None})
        return httpx.Response(200, json={"result": None, "error": f"Unknown action: {action}"})


def _make_client(cfg: AppConfig, server: MultiCardFakeAnkiServer) -> AnkiConnectClient:
    return AnkiConnectClient(
        cfg.anki, http_client=httpx.AsyncClient(transport=httpx.MockTransport(server.handler))
    )


@pytest.mark.asyncio
async def test_uid_first_field_reloom_resolves_headword_and_protects_notes(tmp_path: Path) -> None:
    """Decoupled headword_field reads Expression (not UID first field) during Re-loom & protects Notes."""
    mapping = AnkiMappingConfig(
        deck="Custom::UID",
        note_type="UIDNote",
        dedup_field="UID",
        tags=["ankiloom", "lang::en"],
        fields={
            "UID": "{{ proposal.proposal_id }}",
            "Expression": "{{ selected_fields.headword }}",
            "IPA": "{{ selected_fields.ipa }}",
            "Meaning": "{{ selected_fields.definition }}",
            "Sentence": "{{ selected_fields.example_text }}",
            "Notes": "{{ raw_row.notes or proposal.context_hint or '' }}",
        },
        reloom_updatable_fields=["IPA", "Meaning", "Sentence"],
    )
    assert mapping.resolved_headword_field() == "Expression"
    assert mapping.resolved_dedup_query_field() == "Expression"
    assert mapping.effective_allow_duplicate() is False

    cfg = AppConfig(
        storage=StorageConfig(
            sqlite_state_db=str(tmp_path / "wb.db"),
            sqlite_dict_cache_db=str(tmp_path / "cache.db"),
            tts_cache_dir=str(tmp_path / "tts"),
            local_media_dir=str(tmp_path / "media"),
        ),
        anki=AnkiConfig(auto_provision=False, mappings={"en": mapping}),
    )
    repo = WorkbenchRepo(cfg.storage.sqlite_state_db)
    await repo.init_db()

    server = MultiCardFakeAnkiServer()
    nid, cid = server.seed_note(
        deck_name="Custom::UID",
        model_name="UIDNote",
        fields={
            "UID": "99999999-aaaa-bbbb-cccc-111111111111",
            "Expression": "record",
            "IPA": "/old/",
            "Meaning": "old def",
            "Sentence": "old sentence",
            "Notes": "DO NOT OVERWRITE USER NOTE",
        },
        tags=["lang::en"],
        flags=2,
    )
    client = _make_client(cfg, server)
    media = MediaResolver(cfg, TTSService(cfg.tts, cfg.storage.tts_cache_dir))
    sync = AnkiSyncService(cfg, repo, media, client=client)

    pulled = await sync.pull_flagged_for_reloom()
    assert pulled.imported_count == 1
    reloom_prop = await repo.get_proposal(pulled.proposal_ids[0])
    assert reloom_prop is not None
    assert reloom_prop.selected_fields.headword == "record"  # NOT the UUID!
    assert reloom_prop.selected_fields.ipa == "/old/"
    assert reloom_prop.selected_fields.definition == "old def"

    # Update & push back: whitelist strictly protects Notes and UID
    reloom_prop.selected_fields.definition = "n. 纪录"
    reloom_prop.status = ProposalStatus.APPROVED
    await repo.update_proposal(reloom_prop)

    push_res = await sync.push_approved()
    assert push_res.pushed_count == 1
    assert server.notes[nid]["fields"]["Meaning"]["value"] == "n. 纪录"
    assert server.notes[nid]["fields"]["Notes"]["value"] == "DO NOT OVERWRITE USER NOTE"
    assert server.notes[nid]["fields"]["UID"]["value"] == "99999999-aaaa-bbbb-cccc-111111111111"
    assert server.cards[cid]["flags"] == 0


@pytest.mark.asyncio
async def test_dedup_modes_strict_warn_off_and_allow_duplicate_push(tmp_path: Path) -> None:
    """Verify strict / warn / off intake semantics and allowDuplicate passthrough on push."""
    repo = WorkbenchRepo(tmp_path / "wb.db")
    await repo.init_db()

    server = MultiCardFakeAnkiServer()
    server.seed_note(
        deck_name="AnkiLoom::EN",
        model_name="AnkiLoom_Basic",
        fields={"Word": "record", "Meaning": "n. 纪录"},
    )
    server.seed_note(
        deck_name="AnkiLoom::EN",
        model_name="AnkiLoom_Basic",
        fields={"Word": "record", "Meaning": "v. 录制"},
    )

    cfg = AppConfig(
        storage=StorageConfig(
            sqlite_state_db=str(tmp_path / "wb.db"),
            sqlite_dict_cache_db=str(tmp_path / "cache.db"),
            tts_cache_dir=str(tmp_path / "tts"),
            local_media_dir=str(tmp_path / "media"),
        ),
        anki=AnkiConfig(
            auto_provision=False,
            mappings={
                "en": AnkiMappingConfig(deck="AnkiLoom::EN", dedup_mode="warn"),
                "ja": AnkiMappingConfig(deck="AnkiLoom::JA", dedup_mode="off"),
            },
        ),
    )
    client = _make_client(cfg, server)
    media = MediaResolver(cfg, TTSService(cfg.tts, cfg.storage.tts_cache_dir))
    sync = AnkiSyncService(cfg, repo, media, client=client)

    intake = IntakeService(
        repo,
        default_lang="en",
        anki_dedup_checker=sync.find_existing_headwords,
        anki_count_checker=sync.count_existing_headwords,
        dedup_mode_resolver=lambda lang: cfg.anki.mapping_for_lang(lang).dedup_mode,
    )

    # 1. warn mode allows importing same headword twice with different contexts & sets existing_anki_count=2
    warn_summary = await intake.import_paste(
        "record\tnoun: vinyl\nrecord\tverb: audio\napple", default_lang="en"
    )
    assert warn_summary.imported_count == 3
    assert warn_summary.skipped_duplicate_count == 0
    assert warn_summary.duplicate_warning_count == 2
    assert warn_summary.duplicate_warnings == ["record", "record"]

    imported = [await repo.get_proposal(pid) for pid in warn_summary.proposal_ids]
    assert imported[0] is not None and imported[0].existing_anki_count == 2
    assert imported[1] is not None and imported[1].existing_anki_count == 2
    assert imported[2] is not None and imported[2].existing_anki_count == 0

    # Approve and push both "record" proposals -> warn defaults effective_allow_duplicate=True -> both succeed!
    for idx, prop in enumerate(imported[:2]):
        assert prop is not None
        prop.selected_fields.definition = f"sense {idx + 1}"
        prop.status = ProposalStatus.APPROVED
        await repo.update_proposal(prop)

    push_summary = await sync.push_approved()
    assert push_summary.pushed_count == 2
    assert push_summary.failed_count == 0
    add_calls = [params["note"]["options"]["allowDuplicate"] for action, params in server.calls if action == "addNote"]
    assert add_calls == [True, True]

    # 2. off mode imports even if Anki is completely offline without raising
    async def offline_counter(_lang: str, _words: list[str]) -> dict[str, int]:
        raise AnkiOfflineError("offline")

    offline_intake = IntakeService(
        repo,
        default_lang="ja",
        anki_count_checker=offline_counter,
        dedup_mode_resolver=lambda lang: cfg.anki.mapping_for_lang(lang).dedup_mode,
    )
    off_summary = await offline_intake.import_paste("食べる\n食べる", default_lang="ja")
    assert off_summary.imported_count == 2
    assert off_summary.skipped_duplicate_count == 0

    # 3. warn mode when Anki is offline does not block with 503; annotates message gracefully
    warn_offline_summary = await offline_intake.import_paste("record", default_lang="en")
    assert warn_offline_summary.imported_count == 1
    assert "Anki 离线" in warn_offline_summary.message


def test_clone_proposal_api_reuses_cached_candidates_and_pushes_second_card(tmp_path: Path) -> None:
    """POST /api/proposals/{id}/clone reuses candidates immediately and pushes cleanly even in strict mode."""
    mdx_path = tmp_path / "mini.mdx"
    write_synthetic_mdx(
        mdx_path,
        [
            (
                "record",
                '<div class="head"><span class="ipa">/ˈrek.ɔːd/</span></div>'
                '<div class="sense"><span class="pos">n.</span><span class="def">best achievement</span></div>'
                '<div class="sense"><span class="pos">v.</span><span class="def">store sound</span></div>',
            )
        ],
    )
    dict_db = tmp_path / "mini.sqlite"
    build_raw_sqlite(mdx_path, dict_db, include_mdd=False)

    cfg_path = tmp_path / "config.local.yaml"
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
                            id="mini",
                            label="Mini",
                            tier="L2_CSS",
                            raw_sqlite_path=str(dict_db),
                            selectors={
                                "entry_head": ".head",
                                "ipa": ".ipa",
                                "sense_block": ".sense",
                                "pos": ".pos",
                                "definition": ".def",
                            },
                        )
                    ]
                )
            }
        ),
        anki=AnkiConfig(
            auto_provision=False,
            mappings={"en": AnkiMappingConfig(deck="AnkiLoom::EN", dedup_mode="strict")},
        ),
    )

    server = MultiCardFakeAnkiServer()
    anki_client = _make_client(cfg, server)
    app = create_app(cfg, config_path=cfg_path, anki_client=anki_client)

    with TestClient(app) as client:
        # Import 1 word in strict mode
        intake_resp = client.post("/api/intake/paste", json={"text": "record", "lang": "en"})
        assert intake_resp.status_code == 200
        pid1 = intake_resp.json()["proposal_ids"][0]

        # Fast-enrich card 1
        p1 = client.get(f"/api/proposals/{pid1}").json()
        assert len(p1["candidates"]["definition_items"]) == 2
        assert p1["selected_fields"]["ipa"] == "/ˈrek.ɔːd/"

        # Clone into card 2 -> immediately ENRICHED, reuses candidates, clears definition/example, allow_duplicate_push=True
        clone_resp = client.post(
            f"/api/proposals/{pid1}/clone",
            json={"context_hint": "verb sense", "reset_selection": True},
        )
        assert clone_resp.status_code == 200
        p2 = clone_resp.json()
        assert p2["proposal_id"] != pid1
        assert p2["mode"] == "create"
        assert p2["status"] == "ENRICHED"
        assert p2["context_hint"] == "verb sense"
        assert p2["allow_duplicate_push"] is True
        assert p2["selected_fields"]["headword"] == "record"
        assert p2["selected_fields"]["ipa"] == "/ˈrek.ɔːd/"
        assert p2["selected_fields"]["definition"] == ""
        assert len(p2["candidates"]["definition_items"]) == 2

        # Approve both cards with different definitions and push to Anki (even under strict mode!)
        assert client.patch(f"/api/proposals/{pid1}", json={"definition": "n. best achievement"}).status_code == 200
        assert client.post(f"/api/proposals/{pid1}/approve").status_code == 200

        assert client.patch(f"/api/proposals/{p2['proposal_id']}", json={"definition": "v. store sound"}).status_code == 200
        assert client.post(f"/api/proposals/{p2['proposal_id']}/approve").status_code == 200

        push_resp = client.post("/api/anki/push")
        assert push_resp.status_code == 200
        push_data = push_resp.json()
        assert push_data["pushed_count"] == 2
        assert push_data["failed_count"] == 0
        assert len(server.notes) == 2

        # Structured PUT /api/config can toggle dedup_mode with comment preservation
        put_resp = client.put(
            "/api/config",
            json={"anki": {"mappings": {"en": {"dedup_mode": "warn"}}}},
        )
        assert put_resp.status_code == 200
        assert put_resp.json()["anki"]["mappings"]["en"]["dedup_mode"] == "warn"
