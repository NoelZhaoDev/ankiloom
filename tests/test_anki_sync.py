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

