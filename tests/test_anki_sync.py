from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from ankiloom.anki.client import AnkiConnectClient
from ankiloom.anki.provisioner import ANKILOOM_BASIC_MODEL, AnkiProvisioner
from ankiloom.anki.sync_service import AnkiSyncService
from ankiloom.config import (
    AppConfig,
    DictionariesConfig,
    DictionarySourceConfig,
    LanguageDictionariesConfig,
    StorageConfig,
)
from ankiloom.db.workbench_repo import WorkbenchRepo
from ankiloom.dict_engine.raw_index import build_raw_sqlite
from ankiloom.media.resolver import MediaResolver
from ankiloom.media.tts import TTSService
from ankiloom.models import (
    CardProposal,
    ErrorCode,
    ProposalMode,
    ProposalStatus,
    SelectedFields,
)


class FakeAnkiServer:
    """In-memory mock AnkiConnect RPC server for deterministic testing."""

    def __init__(self, *, decks: list[str] | None = None, models: list[str] | None = None) -> None:
        self.decks: set[str] = set(decks or [])
        self.models: dict[str, dict[str, Any]] = {m: {"existing": True} for m in (models or [])}
        self.notes: dict[int, dict[str, Any]] = {}
        self.cards: dict[int, dict[str, Any]] = {}
        self.media: dict[str, str] = {}
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self._next_note_id = 1000
        self._next_card_id = 5000

    def handler(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        action = body["action"]
        params = body.get("params") or {}
        self.calls.append((action, params))

        if action == "version":
            return httpx.Response(200, json={"result": 6, "error": None})

        if action == "deckNames":
            return httpx.Response(200, json={"result": sorted(self.decks), "error": None})

        if action == "createDeck":
            self.decks.add(params["deck"])
            return httpx.Response(200, json={"result": 1, "error": None})

        if action == "modelNames":
            return httpx.Response(200, json={"result": sorted(self.models.keys()), "error": None})

        if action == "modelFieldNames":
            name = params["modelName"]
            info = self.models.get(name, {})
            fields = info.get("inOrderFields") or [
                "Word",
                "IPA",
                "WordAudio",
                "Meaning",
                "Sentence",
                "SentenceTrans",
                "SentenceAudio",
                "Notes",
            ]
            return httpx.Response(200, json={"result": fields, "error": None})

        if action == "modelTemplates":
            name = params["modelName"]
            info = self.models.get(name, {})
            templates = info.get("templates") or {"Recognition": {"Front": "{{Word}}", "Back": "{{Meaning}}"}}
            return httpx.Response(200, json={"result": templates, "error": None})

        if action == "createModel":
            name = params["modelName"]
            if name in self.models:
                return httpx.Response(200, json={"result": None, "error": "model already exists"})
            self.models[name] = params
            return httpx.Response(200, json={"result": {"name": name}, "error": None})

        if action == "storeMediaFile":
            self.media[params["filename"]] = params["data"]
            return httpx.Response(200, json={"result": params["filename"], "error": None})

        if action == "retrieveMediaFile":
            data = self.media.get(params["filename"])
            return httpx.Response(200, json={"result": data if data is not None else False, "error": None})

        if action == "addNote":
            note = params["note"]
            first_val = next(iter(note["fields"].values()), "")
            for existing in self.notes.values():
                existing_first = next(iter(existing["fields"].values()))["value"]
                if existing_first.lower() == first_val.lower():
                    return httpx.Response(
                        200,
                        json={
                            "result": None,
                            "error": "cannot create note because it is a duplicate",
                        },
                    )
            nid = self._next_note_id
            cid = self._next_card_id
            self._next_note_id += 1
            self._next_card_id += 1
            self.notes[nid] = {
                "noteId": nid,
                "modelName": note["modelName"],
                "tags": list(note.get("tags") or []),
                "fields": {k: {"value": v, "order": i} for i, (k, v) in enumerate(note["fields"].items())},
                "cards": [cid],
            }
            self.cards[cid] = {
                "cardId": cid,
                "note": nid,
                "deckName": note["deckName"],
                "flags": 0,
            }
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
                    word_val = n["fields"].get("Word", {}).get("value", "")
                    if word_val and f'"{word_val}"'.lower() in q.lower():
                        matched.append(nid)
                    elif q.startswith('deck:"') and " (" not in q:
                        deck_q = q.split('deck:"', 1)[1].rstrip('"')
                        if any(self.cards[cid]["deckName"] == deck_q for cid in n["cards"]):
                            matched.append(nid)
            return httpx.Response(200, json={"result": matched, "error": None})

        if action == "notesInfo":
            result = [self.notes[nid] for nid in params["notes"] if nid in self.notes]
            return httpx.Response(200, json={"result": result, "error": None})

        if action == "cardsInfo":
            result = [self.cards[cid] for cid in params["cards"] if cid in self.cards]
            return httpx.Response(200, json={"result": result, "error": None})

        if action == "updateNoteFields":
            note_payload = params["note"]
            nid = note_payload["id"]
            if nid not in self.notes:
                return httpx.Response(200, json={"result": None, "error": "note was not found"})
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


def _make_anki_client(cfg: AppConfig, server: FakeAnkiServer) -> AnkiConnectClient:
    http = httpx.AsyncClient(transport=httpx.MockTransport(server.handler))
    return AnkiConnectClient(cfg.anki, http_client=http)


@pytest.mark.asyncio
async def test_auto_provision_creates_missing_and_idempotently_skips_existing() -> None:
    cfg = AppConfig()
    server = FakeAnkiServer(decks=["AnkiLoom::EN"], models=[])
    client = _make_anki_client(cfg, server)
    provisioner = AnkiProvisioner(cfg.anki, client)

    # First run: EN deck skipped, JA deck created, AnkiLoom_Basic model created
    res1 = await provisioner.ensure_ready()
    assert res1.skipped_decks == ["AnkiLoom::EN"]
    assert res1.created_decks == ["AnkiLoom::JA"]
    assert res1.created_models == [ANKILOOM_BASIC_MODEL]
    assert res1.skipped_models == []

    # Second run: everything skipped idempotently, zero overwrite calls
    calls_before = len(server.calls)
    res2 = await provisioner.ensure_ready()
    assert res2.created_decks == []
    assert res2.created_models == []
    assert set(res2.skipped_decks) == {"AnkiLoom::EN", "AnkiLoom::JA"}
    assert res2.skipped_models == [ANKILOOM_BASIC_MODEL]

    new_actions = [a for a, _ in server.calls[calls_before:]]
    assert "createDeck" not in new_actions
    assert "createModel" not in new_actions
    assert "updateModelTemplates" not in new_actions


@pytest.mark.asyncio
async def test_intake_push_raw_row_passthrough_and_reloom_whitelist_protects_notes(
    tmp_path: Path, synthetic_mdict_files: tuple[Path, Path]
) -> None:
    """Spec §9.2 & §9.3: Verify raw_row renders into Notes on create, and reloom NEVER overwrites Notes + clears flag."""
    mdx_path, _ = synthetic_mdict_files
    dict_sqlite = tmp_path / "mini.sqlite"
    build_raw_sqlite(mdx_path, dict_sqlite)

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
                            id="mini", tier="L2_CSS", raw_sqlite_path=str(dict_sqlite)
                        )
                    ]
                )
            }
        ),
    )
    repo = WorkbenchRepo(cfg.storage.sqlite_state_db)
    await repo.init_db()

    server = FakeAnkiServer()
    anki_client = _make_anki_client(cfg, server)
    tts = TTSService(cfg.tts, cfg.storage.tts_cache_dir)
    media = MediaResolver(cfg, tts)
    sync = AnkiSyncService(cfg, repo, media, client=anki_client)

    # 1. Create mode: raw_row.notes renders into Anki Notes field, media uploaded with MD5 hash
    create_prop = CardProposal(
        mode=ProposalMode.CREATE,
        lang="en",
        status=ProposalStatus.APPROVED,
        raw_row={"notes": "Initial etymology note from CSV"},
        selected_fields=SelectedFields(
            headword="record",
            ipa="/ˈrek.ɔːd/",
            word_audio_uri="mdd://mini/record_us.mp3",
            definition="n. 纪录",
            example_text="She broke the world record.",
            example_translation="她打破了世界纪录。",
            example_audio_uri="mdd://mini/ex_record_1.mp3",
        ),
    )
    await repo.create_proposal(create_prop)

    push1 = await sync.push_approved()
    assert push1.pushed_count == 1
    assert push1.failed_count == 0
    assert len(server.media) == 2
    assert all(fn.startswith("ankiloom_mdd_") for fn in server.media)

    synced_note_id = next(iter(server.notes.keys()))
    note = server.notes[synced_note_id]
    assert note["fields"]["Word"]["value"] == "record"
    assert note["fields"]["Notes"]["value"] == "Initial etymology note from CSV"
    assert note["fields"]["WordAudio"]["value"].startswith("[sound:ankiloom_mdd_")

    # Simulate user editing Notes in Anki during review & setting Orange Flag (flag:2)
    note["fields"]["Notes"]["value"] = "USER HANDWRITTEN MNEMONIC - MUST NEVER BE OVERWRITTEN"
    card_id = note["cards"][0]
    server.cards[card_id]["flags"] = 2

    # 2. Pull orange-flagged card for Re-loom
    pull_summary = await sync.pull_flagged_for_reloom()
    assert pull_summary.imported_count == 1
    reloom_pid = pull_summary.proposal_ids[0]
    reloom_prop = await repo.get_proposal(reloom_pid)
    assert reloom_prop is not None
    assert reloom_prop.mode == ProposalMode.RELOOM
    assert reloom_prop.anki_note_id == synced_note_id

    # User picks a better sentence and approves reloom
    reloom_prop.selected_fields.definition = "n. 世界纪录；黑胶唱片"
    reloom_prop.selected_fields.example_text = "Keep a record of all expenses."
    reloom_prop.selected_fields.example_translation = "记录所有开支。"
    reloom_prop.selected_fields.example_audio_uri = "mdd://mini/ex_record_1.mp3"
    reloom_prop.status = ProposalStatus.APPROVED
    await repo.update_proposal(reloom_prop)

    push2 = await sync.push_approved()
    assert push2.pushed_count == 1
    assert push2.failed_count == 0

    # Verify updateNoteFields RPC payload NEVER contained Notes!
    update_calls = [params for action, params in server.calls if action == "updateNoteFields"]
    assert len(update_calls) == 1
    sent_fields = update_calls[0]["note"]["fields"]
    assert "Notes" not in sent_fields
    assert "Word" not in sent_fields
    assert sent_fields["Sentence"] == "Keep a record of all expenses."

    # Verify user's handwritten Notes in Anki is 100% intact AND orange flag is auto-cleared!
    assert (
        server.notes[synced_note_id]["fields"]["Notes"]["value"]
        == "USER HANDWRITTEN MNEMONIC - MUST NEVER BE OVERWRITTEN"
    )
    assert server.cards[card_id]["flags"] == 0


@pytest.mark.asyncio
async def test_anki_exception_matrix_off_404_and_dup(tmp_path: Path) -> None:
    cfg = AppConfig(
        storage=StorageConfig(
            sqlite_state_db=str(tmp_path / "wb.db"),
            sqlite_dict_cache_db=str(tmp_path / "cache.db"),
            tts_cache_dir=str(tmp_path / "tts"),
            local_media_dir=str(tmp_path / "media"),
        )
    )
    repo = WorkbenchRepo(cfg.storage.sqlite_state_db)
    await repo.init_db()
    tts = TTSService(cfg.tts, cfg.storage.tts_cache_dir)
    media = MediaResolver(cfg, tts)

    # 1. E-ANKI-OFF keeps APPROVED card safely in local queue
    def offline_handler(_req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("Connection refused")

    offline_client = AnkiConnectClient(
        cfg.anki, http_client=httpx.AsyncClient(transport=httpx.MockTransport(offline_handler))
    )
    offline_sync = AnkiSyncService(cfg, repo, media, client=offline_client)
    p_off = CardProposal(
        mode=ProposalMode.CREATE,
        lang="en",
        status=ProposalStatus.APPROVED,
        selected_fields=SelectedFields(headword="offline_word", definition="meaning"),
    )
    await repo.create_proposal(p_off)
    res_off = await offline_sync.push_approved()
    assert res_off.error_code == ErrorCode.E_ANKI_OFF
    still_approved = await repo.get_proposal(p_off.proposal_id)
    assert still_approved is not None and still_approved.status == ProposalStatus.APPROVED

    # 2. E-ANKI-404 (reloom target deleted) + resolve via "recreate"
    server = FakeAnkiServer()
    online_client = _make_anki_client(cfg, server)
    online_sync = AnkiSyncService(cfg, repo, media, client=online_client)

    # Push p_off now that Anki is online
    res_retry = await online_sync.push_approved()
    assert res_retry.pushed_count == 1

    # Create reloom targeting deleted note 999999
    p_404 = CardProposal(
        mode=ProposalMode.RELOOM,
        lang="en",
        status=ProposalStatus.APPROVED,
        anki_note_id=999999,
        selected_fields=SelectedFields(headword="deleted_word", definition="revived"),
    )
    await repo.create_proposal(p_404)
    res_404 = await online_sync.push_approved()
    assert res_404.failed_count == 1
    assert res_404.conflicts[0].error_code == ErrorCode.E_ANKI_404

    resolved_404 = await online_sync.resolve_conflict(p_404.proposal_id, "recreate")
    assert resolved_404.mode == ProposalMode.CREATE
    assert resolved_404.status == ProposalStatus.APPROVED
    res_recreated = await online_sync.push_approved()
    assert res_recreated.pushed_count == 1

    # 3. E-ANKI-DUP (addNote duplicate collision) -> resolve via "update_whitelist"
    p_dup = CardProposal(
        mode=ProposalMode.CREATE,
        lang="en",
        status=ProposalStatus.APPROVED,
        selected_fields=SelectedFields(headword="offline_word", definition="updated def"),
    )
    await repo.create_proposal(p_dup)
    res_dup = await online_sync.push_approved()
    assert res_dup.failed_count == 1
    assert res_dup.conflicts[0].error_code == ErrorCode.E_ANKI_DUP
    existing_nid = res_dup.conflicts[0].existing_note_id
    assert existing_nid is not None

    resolved_dup = await online_sync.resolve_conflict(
        p_dup.proposal_id, "update_whitelist", existing_note_id=existing_nid
    )
    assert resolved_dup.mode == ProposalMode.RELOOM
    res_updated = await online_sync.push_approved()
    assert res_updated.pushed_count == 1
    assert server.notes[existing_nid]["fields"]["Meaning"]["value"] == "updated def"


@pytest.mark.asyncio
async def test_three_column_xlsx_context_hint_maps_to_anki_notes_and_reloom_protects(
    tmp_path: Path,
) -> None:
    """Default 3-column Excel (headword, lang, context_hint) must populate Anki Notes via fallback."""
    from openpyxl import Workbook

    from ankiloom.intake.importer import IntakeService

    xlsx_path = tmp_path / "three_cols.xlsx"
    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.append(["headword", "lang", "context_hint"])
    ws.append(["record", "en", "noun: sports achievement"])
    ws.append(["apple", "en", ""])
    wb.save(xlsx_path)
    wb.close()

    cfg = AppConfig(
        storage=StorageConfig(
            sqlite_state_db=str(tmp_path / "wb.db"),
            sqlite_dict_cache_db=str(tmp_path / "cache.db"),
            tts_cache_dir=str(tmp_path / "tts"),
            local_media_dir=str(tmp_path / "media"),
        )
    )
    repo = WorkbenchRepo(cfg.storage.sqlite_state_db)
    await repo.init_db()

    intake = IntakeService(repo, default_lang="en")
    summary = await intake.import_file(xlsx_path)
    assert summary.imported_count == 2

    proposals = await repo.list_proposals()
    for p in proposals:
        p.selected_fields.definition = f"def for {p.selected_fields.headword}"
        p.status = ProposalStatus.APPROVED
        await repo.update_proposal(p)

    server = FakeAnkiServer()
    anki_client = _make_anki_client(cfg, server)
    tts = TTSService(cfg.tts, cfg.storage.tts_cache_dir)
    media = MediaResolver(cfg, tts)
    sync = AnkiSyncService(cfg, repo, media, client=anki_client)

    push_res = await sync.push_approved()
    assert push_res.pushed_count == 2
    assert push_res.failed_count == 0

    notes_by_word = {
        n["fields"]["Word"]["value"]: n for n in server.notes.values()
    }
    assert notes_by_word["record"]["fields"]["Notes"]["value"] == "noun: sports achievement"
    assert notes_by_word["apple"]["fields"]["Notes"]["value"] == ""

    # Verify raw_row.notes still takes precedence when both notes and context_hint exist
    both_prop = CardProposal(
        mode=ProposalMode.CREATE,
        lang="en",
        context_hint="fallback hint",
        raw_row={"notes": "explicit notes column"},
        status=ProposalStatus.APPROVED,
        selected_fields=SelectedFields(headword="vivid", definition="adj. 生动的"),
    )
    await repo.create_proposal(both_prop)
    push_both = await sync.push_approved()
    assert push_both.pushed_count == 1
    vivid_note = next(
        n for n in server.notes.values() if n["fields"]["Word"]["value"] == "vivid"
    )
    assert vivid_note["fields"]["Notes"]["value"] == "explicit notes column"

    # Re-loom anti-overwrite iron rule: Notes must still NEVER be sent in updateNoteFields
    record_note = notes_by_word["record"]
    record_note["fields"]["Notes"]["value"] = "USER EDITED NOTE"
    reloom_prop = CardProposal(
        mode=ProposalMode.RELOOM,
        lang="en",
        context_hint="should never overwrite",
        anki_note_id=record_note["noteId"],
        anki_card_ids=record_note["cards"],
        status=ProposalStatus.APPROVED,
        selected_fields=SelectedFields(headword="record", definition="n. 新释义"),
    )
    await repo.create_proposal(reloom_prop)
    push_reloom = await sync.push_approved()
    assert push_reloom.pushed_count == 1
    assert server.notes[record_note["noteId"]]["fields"]["Notes"]["value"] == "USER EDITED NOTE"


@pytest.mark.asyncio
async def test_deleted_anki_card_can_be_reimported_online_while_offline_enforces_history(
    tmp_path: Path,
) -> None:
    """End-to-end SSOT test: deleting a card in Anki allows re-import online without erasing local history."""
    from ankiloom.anki.client import AnkiOfflineError
    from ankiloom.intake.importer import IntakeService

    cfg = AppConfig(
        storage=StorageConfig(
            sqlite_state_db=str(tmp_path / "wb.db"),
            sqlite_dict_cache_db=str(tmp_path / "cache.db"),
            tts_cache_dir=str(tmp_path / "tts"),
            local_media_dir=str(tmp_path / "media"),
        )
    )
    repo = WorkbenchRepo(cfg.storage.sqlite_state_db)
    await repo.init_db()

    server = FakeAnkiServer()
    online_client = _make_anki_client(cfg, server)
    tts = TTSService(cfg.tts, cfg.storage.tts_cache_dir)
    media = MediaResolver(cfg, tts)
    sync = AnkiSyncService(cfg, repo, media, client=online_client)
    intake = IntakeService(repo, default_lang="en", anki_dedup_checker=sync.find_existing_headwords)

    # 1. Import, approve, and push "record" to Anki
    res1 = await intake.import_paste("record", default_lang="en")
    assert res1.imported_count == 1
    p1 = await repo.get_proposal(res1.proposal_ids[0])
    assert p1 is not None
    p1.selected_fields.definition = "n. 纪录"
    p1.status = ProposalStatus.APPROVED
    await repo.update_proposal(p1)

    push1 = await sync.push_approved()
    assert push1.pushed_count == 1

    # 2. While card still exists in Anki, re-import is blocked by live Anki check
    dup_online = await intake.import_paste("record", default_lang="en")
    assert dup_online.imported_count == 0
    assert dup_online.skipped_duplicate_count == 1

    # 3. User deletes the card in Anki -> live online re-import succeeds immediately!
    server.notes.clear()
    server.cards.clear()
    reimport_online = await intake.import_paste("record", default_lang="en")
    assert reimport_online.imported_count == 1
    assert reimport_online.skipped_duplicate_count == 0

    # Mark re-imported proposal skipped so active queue doesn't block offline check
    p2 = await repo.get_proposal(reimport_online.proposal_ids[0])
    assert p2 is not None
    p2.status = ProposalStatus.SKIPPED
    await repo.update_proposal(p2)

    # 4. If Anki goes offline, default refuses to import; explicit fallback enforces preserved local history
    def offline_handler(_req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("Connection refused")

    offline_client = AnkiConnectClient(
        cfg.anki, http_client=httpx.AsyncClient(transport=httpx.MockTransport(offline_handler))
    )
    offline_sync = AnkiSyncService(cfg, repo, media, client=offline_client)
    offline_intake = IntakeService(
        repo, default_lang="en", anki_dedup_checker=offline_sync.find_existing_headwords
    )

    with pytest.raises(AnkiOfflineError):
        await offline_intake.import_paste("record", default_lang="en")

    fb = await offline_intake.import_paste("record", default_lang="en", allow_offline_fallback=True)
    assert fb.imported_count == 0
    assert fb.skipped_duplicate_count == 1
    assert "Anki 离线" in fb.message


@pytest.mark.asyncio
async def test_custom_template_reloom_infers_mapped_fields_and_preserves_unmanaged(
    tmp_path: Path,
) -> None:
    """Custom Anki Note Types prefill existing mapped fields on Re-loom and never touch private fields."""
    from ankiloom.config import AnkiConfig, AnkiMappingConfig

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
                "en": AnkiMappingConfig(
                    deck="MyVocab::English",
                    note_type="MyCustomMining",
                    dedup_field="Expression",
                    tags=["ankiloom", "lang::en"],
                    fields={
                        "Expression": "{{ selected_fields.headword }}",
                        "Reading": "{{ selected_fields.ipa }}",
                        "Glossary": "{{ selected_fields.definition }}",
                        "Context": "{{ selected_fields.example_text }}",
                        "ContextTrans": "{{ selected_fields.example_translation }}",
                    },
                    reloom_updatable_fields=["Reading", "Glossary", "Context", "ContextTrans"],
                )
            },
        ),
    )
    repo = WorkbenchRepo(cfg.storage.sqlite_state_db)
    await repo.init_db()

    server = FakeAnkiServer(decks=["MyVocab::English"], models=["MyCustomMining"])
    # Existing card in user's custom 8-field template (including 3 private user fields)
    server.notes[2001] = {
        "noteId": 2001,
        "modelName": "MyCustomMining",
        "tags": ["lang::en", "book::dune"],
        "fields": {
            "Expression": {"value": "ephemeral", "order": 0},
            "Reading": {"value": "/ɪˈfem.ər.əl/", "order": 1},
            "Glossary": {"value": "old definition", "order": 2},
            "Context": {"value": "old sentence", "order": 3},
            "ContextTrans": {"value": "旧译文", "order": 4},
            "Mnemonic": {"value": "MY HANDWRITTEN MNEMONIC", "order": 5},
            "Screenshot": {"value": '<img src="ep01.jpg">', "order": 6},
            "PersonalNotes": {"value": "NEVER OVERWRITE ME", "order": 7},
        },
        "cards": [6001],
    }
    server.cards[6001] = {
        "cardId": 6001,
        "note": 2001,
        "deckName": "MyVocab::English",
        "flags": 2,
    }

    client = _make_anki_client(cfg, server)
    tts = TTSService(cfg.tts, cfg.storage.tts_cache_dir)
    media = MediaResolver(cfg, tts)
    sync = AnkiSyncService(cfg, repo, media, client=client)

    pulled = await sync.pull_flagged_for_reloom()
    assert pulled.imported_count == 1
    prop = await repo.get_proposal(pulled.proposal_ids[0])
    assert prop is not None
    assert prop.mode == ProposalMode.RELOOM
    assert prop.selected_fields.headword == "ephemeral"
    assert prop.selected_fields.ipa == "/ɪˈfem.ər.əl/"
    assert prop.selected_fields.definition == "old definition"
    assert prop.selected_fields.example_text == "old sentence"
    assert prop.selected_fields.example_translation == "旧译文"

    # Update definition/example and push back
    prop.selected_fields.definition = "adj. 短暂的，转瞬即逝的"
    prop.selected_fields.example_text = "Fame in the digital age is often ephemeral."
    prop.selected_fields.example_translation = "数字时代的名气往往转瞬即逝。"
    prop.status = ProposalStatus.APPROVED
    await repo.update_proposal(prop)

    push_res = await sync.push_approved()
    assert push_res.pushed_count == 1

    # Verify ONLY whitelisted fields updated; private user fields & Expression remain intact
    updated_fields = server.notes[2001]["fields"]
    assert updated_fields["Glossary"]["value"] == "adj. 短暂的，转瞬即逝的"
    assert updated_fields["Context"]["value"] == "Fame in the digital age is often ephemeral."
    assert updated_fields["Mnemonic"]["value"] == "MY HANDWRITTEN MNEMONIC"
    assert updated_fields["Screenshot"]["value"] == '<img src="ep01.jpg">'
    assert updated_fields["PersonalNotes"]["value"] == "NEVER OVERWRITE ME"
    assert server.cards[6001]["flags"] == 0


@pytest.mark.asyncio
async def test_reloom_combined_example_field_does_not_duplicate_and_preserves_original_audio(
    tmp_path: Path, synthetic_mdict_files: tuple[Path, Path]
) -> None:
    """Re-loom cards with combined example+translation templates and existing audio must:
    1. Split combined example/translation cleanly (no duplication on round-trip push).
    2. Preserve original Anki word & example audio as anki:// URIs without dict/TTS overwrite.
    3. Allow explicit override when user picks a new dictionary pronunciation or example.
    """
    import base64

    from ankiloom.anki.sync_service import _split_combined_example_field
    from ankiloom.config import AnkiConfig, AnkiMappingConfig
    from ankiloom.db.cache_repo import DictCacheRepo
    from ankiloom.dict_engine.aggregator import DictionaryAggregator
    from ankiloom.scheduler.queue import PrefetchPriority, PrefetchScheduler, _PrefetchJob
    from ankiloom.scheduler.sse import ProposalEventBus
    from tests.conftest import FAKE_MP3_WORD

    # Unit checks for _split_combined_example_field across template variants
    br_tpl = (
        "{{ selected_fields.example_text }}"
        "{% if selected_fields.example_translation %}<br>{{ selected_fields.example_translation }}{% endif %}"
    )
    assert _split_combined_example_field("Hello world.<br>你好世界。", br_tpl) == (
        "Hello world.",
        "你好世界。",
    )
    assert _split_combined_example_field("Hello world.<br />你好世界。", br_tpl) == (
        "Hello world.",
        "你好世界。",
    )
    assert _split_combined_example_field("Only English sentence.", br_tpl) == (
        "Only English sentence.",
        "",
    )
    div_tpl = (
        "{{ selected_fields.example_text }}"
        '{% if selected_fields.example_translation %}<br><div class="cn">{{ selected_fields.example_translation }}</div>{% endif %}'
    )
    assert _split_combined_example_field(
        'Line one.<br/><div class="cn">中文翻译</div>', div_tpl
    ) == ("Line one.", "中文翻译")

    mdx_path, _ = synthetic_mdict_files
    dict_sqlite = tmp_path / "mini.sqlite"
    build_raw_sqlite(mdx_path, dict_sqlite)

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
                            tier="L2_CSS",
                            raw_sqlite_path=str(dict_sqlite),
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
                        )
                    ]
                )
            }
        ),
        anki=AnkiConfig(
            auto_provision=False,
            mappings={
                "en": AnkiMappingConfig(
                    deck="英语",
                    note_type="eng",
                    dedup_field="id",
                    headword_field="lemma",
                    dedup_mode="warn",
                    tags=["ankiloom", "lang::en"],
                    fields={
                        "id": "{{ proposal.proposal_id }}",
                        "lemma": "{{ selected_fields.headword }}",
                        "IPA": "{{ selected_fields.ipa }}",
                        "aud_w": "{{ selected_fields.word_audio_uri | to_anki_sound }}",
                        "sense": "{{ selected_fields.definition }}",
                        "example": br_tpl,
                        "aud_e": "{{ selected_fields.example_audio_uri | to_anki_sound }}",
                        "notes": "{{ raw_row.notes or proposal.context_hint or '' }}",
                    },
                    reloom_updatable_fields=["IPA", "aud_w", "sense", "example", "aud_e"],
                )
            },
        ),
    )

    repo = WorkbenchRepo(cfg.storage.sqlite_state_db)
    cache = DictCacheRepo(cfg.storage.sqlite_dict_cache_db)
    await repo.init_db()
    await cache.init_db()

    server = FakeAnkiServer(decks=["英语"], models=["eng"])
    server.media["orig_word.mp3"] = base64.b64encode(FAKE_MP3_WORD).decode("ascii")
    server.media["orig_ex.mp3"] = base64.b64encode(FAKE_MP3_WORD).decode("ascii")
    server.notes[3001] = {
        "noteId": 3001,
        "modelName": "eng",
        "tags": ["ankiloom", "lang::en"],
        "fields": {
            "id": {"value": "existing-uid-1", "order": 0},
            "lemma": {"value": "record", "order": 1},
            "IPA": {"value": "/ˈrek.ɔːd/", "order": 2},
            "aud_w": {"value": "[sound:orig_word.mp3]", "order": 3},
            "sense": {"value": "old definition", "order": 4},
            "example": {"value": "She broke the world record.<br>她打破了世界纪录。", "order": 5},
            "aud_e": {"value": "[sound:orig_ex.mp3]", "order": 6},
            "notes": {"value": "USER NOTE SAFE", "order": 7},
        },
        "cards": [7001],
    }
    server.cards[7001] = {
        "cardId": 7001,
        "note": 3001,
        "deckName": "英语",
        "flags": 2,
    }

    tts_calls = 0

    async def fail_if_tts_called(text: str, voice: str, out_path: Path) -> None:
        nonlocal tts_calls
        tts_calls += 1
        out_path.write_bytes(FAKE_MP3_WORD)

    anki_client = _make_anki_client(cfg, server)
    tts = TTSService(cfg.tts, cfg.storage.tts_cache_dir, synthesizer=fail_if_tts_called)
    media = MediaResolver(cfg, tts, anki_media_fetcher=anki_client.retrieve_media_file)
    sync = AnkiSyncService(cfg, repo, media, client=anki_client)
    agg = DictionaryAggregator(cfg, cache)
    scheduler = PrefetchScheduler(cfg, repo, agg, tts, ProposalEventBus())

    # 1. Pull flagged card
    pulled = await sync.pull_flagged_for_reloom()
    assert pulled.imported_count == 1
    prop = await repo.get_proposal(pulled.proposal_ids[0])
    assert prop is not None
    assert prop.selected_fields.example_text == "She broke the world record."
    assert prop.selected_fields.example_translation == "她打破了世界纪录。"
    assert prop.selected_fields.word_audio_uri == "anki://orig_word.mp3"
    assert prop.selected_fields.example_audio_uri == "anki://orig_ex.mp3"
    assert prop.selected_fields.extra["reloom_original"]["word_audio_uri"] == "anki://orig_word.mp3"
    assert prop.selected_fields.extra["reloom_original"]["example_audio_uri"] == "anki://orig_ex.mp3"

    # 2. Background enrichment + scheduler must NOT overwrite original word/example audio or trigger TTS
    await scheduler.process_one_job(
        int(PrefetchPriority.P1_WINDOW),
        _PrefetchJob(proposal_id=prop.proposal_id, allow_slow_l3=False, presynthesize_first_tts=True),
    )
    enriched = await repo.get_proposal(prop.proposal_id)
    assert enriched is not None
    assert enriched.status == ProposalStatus.ENRICHED
    assert len(enriched.candidates.pronunciations) > 0
    assert enriched.selected_fields.word_audio_uri == "anki://orig_word.mp3"
    assert enriched.selected_fields.example_audio_uri == "anki://orig_ex.mp3"
    assert tts_calls == 0

    # Streaming original Anki audio via MediaResolver works cleanly
    streamed = await media.resolve("anki://orig_word.mp3")
    assert streamed.data == FAKE_MP3_WORD
    assert streamed.anki_filename == "orig_word.mp3"

    # 3. User edits only definition, keeps original audio/example, approves and pushes
    enriched.selected_fields.definition = "n. 世界纪录；唱片（精修）"
    enriched.status = ProposalStatus.APPROVED
    await repo.update_proposal(enriched)

    store_calls_before = sum(1 for a, _ in server.calls if a == "storeMediaFile")
    push_res = await sync.push_approved()
    assert push_res.pushed_count == 1
    assert push_res.failed_count == 0
    store_calls_after = sum(1 for a, _ in server.calls if a == "storeMediaFile")
    # anki:// files already live in Anki collection.media -> zero redundant storeMediaFile calls
    assert store_calls_after == store_calls_before

    updated = server.notes[3001]["fields"]
    assert updated["sense"]["value"] == "n. 世界纪录；唱片（精修）"
    assert updated["example"]["value"] == "She broke the world record.<br>她打破了世界纪录。"
    assert updated["aud_w"]["value"] == "[sound:orig_word.mp3]"
    assert updated["aud_e"]["value"] == "[sound:orig_ex.mp3]"
    assert updated["notes"]["value"] == "USER NOTE SAFE"
    assert server.cards[7001]["flags"] == 0
    assert tts_calls == 0

    # 4. Re-flag the card and verify explicit override with dictionary audio works cleanly
    server.cards[7001]["flags"] = 2
    pulled2 = await sync.pull_flagged_for_reloom()
    assert pulled2.imported_count == 1
    prop2 = await repo.get_proposal(pulled2.proposal_ids[0])
    assert prop2 is not None
    prop2.selected_fields.word_audio_uri = "mdd://mini/record_us.mp3"
    prop2.selected_fields.example_text = "Keep a record of expenses."
    prop2.selected_fields.example_translation = "记录开支。"
    prop2.selected_fields.example_audio_uri = "mdd://mini/ex_record_1.mp3"
    prop2.status = ProposalStatus.APPROVED
    await repo.update_proposal(prop2)

    push_res2 = await sync.push_approved()
    assert push_res2.pushed_count == 1
    updated2 = server.notes[3001]["fields"]
    assert updated2["example"]["value"] == "Keep a record of expenses.<br>记录开支。"
    assert updated2["aud_w"]["value"].startswith("[sound:ankiloom_mdd_")
    assert updated2["aud_e"]["value"].startswith("[sound:ankiloom_mdd_")

