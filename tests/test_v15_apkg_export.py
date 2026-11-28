from __future__ import annotations

import json
import sqlite3
import zipfile
from pathlib import Path

from fastapi.testclient import TestClient

from ankiloom.anki.client import AnkiConnectClient, AnkiOfflineError
from ankiloom.anki.provisioner import (
    ANKILOOM_BASIC_FIELDS,
    ANKILOOM_BASIC_MODEL,
    ANKILOOM_BASIC_MODEL_ID,
)
from ankiloom.api.app import create_app
from ankiloom.config import (
    DEFAULT_ANKI_FIELDS,
    DEFAULT_RELOOM_UPDATABLE_FIELDS,
    AnkiConfig,
    AppConfig,
    DictionariesConfig,
    DictionarySourceConfig,
    FieldPriorityConfig,
    LanguageDictionariesConfig,
    StorageConfig,
    TTSConfig,
    load_config,
)
from ankiloom.dict_engine.raw_index import build_raw_sqlite
from ankiloom.media.tts import TTSService
from ankiloom.models import CardProposal, ProposalMode, ProposalStatus, SelectedFields
from tests.helpers.mdict_fixture import write_synthetic_mdd, write_synthetic_mdx


class _ExplodingAnkiClient(AnkiConnectClient):
    """Raises AssertionError if called in apkg-only mode, proving zero AnkiConnect calls."""

    async def version(self) -> int:
        raise AssertionError("AnkiConnect.version() must not be called in apkg mode")

    async def find_notes(self, query: str) -> list[int]:
        raise AssertionError("AnkiConnect.find_notes() must not be called in apkg mode")

    async def model_templates(self, model_name: str) -> dict[str, dict[str, str]]:
        raise AssertionError("AnkiConnect.model_templates() must not be called in apkg mode")

    async def model_styling(self, model_name: str) -> str:
        raise AssertionError("AnkiConnect.model_styling() must not be called in apkg mode")


class _OfflineAnkiClient(AnkiConnectClient):
    async def version(self) -> int:
        raise AnkiOfflineError("offline")

    async def find_notes(self, query: str) -> list[int]:
        raise AnkiOfflineError("offline")


async def _fake_tts_synthesizer(text: str, voice: str, out_path: Path) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(b"ID3\x03\x00\x00\x00\x00\x00\x00" + text.encode("utf-8"))


def test_ankiloom_basic_extended_11_fields_and_whitelist() -> None:
    assert ANKILOOM_BASIC_FIELDS == [
        "Word",
        "IPA",
        "WordAudio",
        "POS",
        "Meaning",
        "Sentence",
        "SentenceTrans",
        "SentenceAudio",
        "Notes",
        "Extra",
        "ID",
    ]
    assert list(DEFAULT_ANKI_FIELDS.keys()) == ANKILOOM_BASIC_FIELDS
    assert "POS" in DEFAULT_RELOOM_UPDATABLE_FIELDS
    assert "Notes" not in DEFAULT_RELOOM_UPDATABLE_FIELDS
    assert "Extra" not in DEFAULT_RELOOM_UPDATABLE_FIELDS
    assert "ID" not in DEFAULT_RELOOM_UPDATABLE_FIELDS


def test_env_overrides_for_container_deployment(tmp_path: Path, monkeypatch) -> None:
    cfg_file = tmp_path / "config.local.yaml"
    cfg_file.write_text("version: '1.5'\n", encoding="utf-8")

    monkeypatch.setenv("ANKILOOM_HOST", "0.0.0.0")
    monkeypatch.setenv("ANKILOOM_PORT", "9876")
    monkeypatch.setenv("ANKILOOM_DELIVERY_MODE", "apkg")
    monkeypatch.setenv("ANKILOOM_ANKI_CONNECT_URL", "http://host.docker.internal:8765")
    monkeypatch.setenv("ANKILOOM_API_TOKEN", "super-secret-token")

    cfg = load_config(cfg_file)
    assert cfg.runtime.host == "0.0.0.0"
    assert cfg.runtime.port == 9876
    assert cfg.anki.delivery_mode == "apkg"
    assert cfg.anki.connect_url == "http://host.docker.internal:8765"
    assert cfg.auth.enabled is True
    assert cfg.auth.api_token == "super-secret-token"


def test_apkg_mode_skips_ankiconnect_and_disables_reloom_push_snapshot(tmp_path: Path) -> None:
    cfg = AppConfig(
        storage=StorageConfig(
            sqlite_state_db=str(tmp_path / "wb.db"),
            sqlite_dict_cache_db=str(tmp_path / "cache.db"),
            tts_cache_dir=str(tmp_path / "tts"),
            apkg_export_dir=str(tmp_path / "exports"),
        ),
        anki=AnkiConfig(delivery_mode="apkg"),
    )
    app = create_app(cfg, anki_client=_ExplodingAnkiClient(cfg.anki))

    with TestClient(app) as client:
        status = client.get("/api/anki/status")
        assert status.status_code == 200
        sdata = status.json()
        assert sdata["delivery_mode"] == "apkg"
        assert sdata["apkg_ready"] is True
        assert sdata["error_code"] is None

        hc = client.post("/api/health/check")
        assert hc.status_code == 200
        assert hc.json()["anki"]["status"] == "ok"

        # Intake works in strict mode without AnkiConnect (no 503!)
        intake1 = client.post("/api/intake/paste", json={"text": "ephemeral", "lang": "en"})
        assert intake1.status_code == 200
        assert intake1.json()["imported_count"] == 1

        # Second intake of same word deduplicates cleanly via local workbench.db
        intake2 = client.post("/api/intake/paste", json={"text": "ephemeral", "lang": "en"})
        assert intake2.status_code == 200
        assert intake2.json()["imported_count"] == 0
        assert intake2.json()["skipped_duplicate_count"] == 1

        # AnkiConnect-only endpoints return 400 E-MODE-UNSUPPORTED
        for endpoint in ("/api/anki/pull-flagged", "/api/anki/push", "/api/snapshot/export"):
            resp = client.post(endpoint)
            assert resp.status_code == 400
            assert resp.json()["detail"]["error_code"] == "E-MODE-UNSUPPORTED"


def test_apkg_export_builds_valid_anki2_archive_with_media_and_option_a_lifecycle(
    tmp_path: Path,
) -> None:
    # Build synthetic MDX + MDD audio fixture
    mdx_path = tmp_path / "synth.mdx"
    mdd_path = tmp_path / "synth.mdd"
    fake_mp3 = b"ID3\x03\x00\x00\x00\x00\x00\x00FAKE_MDD_WORD_AUDIO_DATA"
    write_synthetic_mdx(
        mdx_path,
        [
            (
                "ephemeral",
                '<div class="head"><span class="ipa">/ɪˈfem.ər.əl/</span>'
                '<a class="aud" href="sound://ephemeral.mp3">play</a></div>'
                '<div class="sense"><span class="pos">adj.</span>'
                '<span class="def">短暂的；转瞬即逝的</span></div>',
            )
        ],
    )
    write_synthetic_mdd(mdd_path, [("ephemeral.mp3", fake_mp3)])
    sqlite_path = tmp_path / "synth.sqlite"
    build_raw_sqlite(mdx_path, sqlite_path, mdd_paths=[mdd_path])

    cfg = AppConfig(
        storage=StorageConfig(
            sqlite_state_db=str(tmp_path / "wb.db"),
            sqlite_dict_cache_db=str(tmp_path / "cache.db"),
            tts_cache_dir=str(tmp_path / "tts"),
            apkg_export_dir=str(tmp_path / "exports"),
        ),
        tts=TTSConfig(enabled=True, auto_generate_on_select=True),
        dictionaries=DictionariesConfig.model_validate(
            {
                "en": LanguageDictionariesConfig(
                    sources=[
                        DictionarySourceConfig(
                            id="synth",
                            label="Synth",
                            tier="L2_CSS",
                            trigger_mode="always",
                            raw_sqlite_path=str(sqlite_path),
                            selectors={
                                "entry_head": ".head",
                                "ipa": ".ipa",
                                "word_audio": "a.aud[href^='sound://']",
                                "sense_block": ".sense",
                                "pos": ".pos",
                                "definition": ".def",
                            },
                        )
                    ],
                    field_priority=FieldPriorityConfig(
                        ipa=["synth"], word_audio=["synth"], definition=["synth"]
                    ),
                )
            }
        ),
        anki=AnkiConfig(delivery_mode="apkg", apkg_history_limit=2),
    )

    tts_stub = TTSService(
        cfg.tts, cfg.storage.tts_cache_dir, synthesizer=_fake_tts_synthesizer
    )
    app = create_app(
        cfg,
        anki_client=_ExplodingAnkiClient(cfg.anki),
        tts_service=tts_stub,
    )

    with TestClient(app) as client:
        # Import English + Japanese words
        r_en = client.post(
            "/api/intake/paste",
            json={"text": "ephemeral\tfrom reading", "lang": "en"},
        )
        r_ja = client.post(
            "/api/intake/paste",
            json={"text": "刹那\t文学表达", "lang": "ja"},
        )
        en_id = r_en.json()["proposal_ids"][0]
        ja_id = r_ja.json()["proposal_ids"][0]

        # Enrich & edit fields including POS, Extra, Example (triggers TTS)
        client.get(f"/api/proposals/{en_id}")
        client.patch(
            f"/api/proposals/{en_id}",
            json={
                "pos": "adj.",
                "definition": "短暂的",
                "example_text": "Fame is ephemeral.",
                "example_translation": "名声是短暂的。",
                "extra": {"notes": "手写备注", "extra": "词源 Greek ephemeros"},
            },
        )
        assert client.post(f"/api/proposals/{en_id}/approve").status_code == 200

        client.patch(
            f"/api/proposals/{ja_id}",
            json={"pos": "名", "definition": "一瞬间"},
        )
        assert client.post(f"/api/proposals/{ja_id}/approve").status_code == 200

        # Export APKG
        exp_resp = client.post("/api/anki/export-apkg")
        assert exp_resp.status_code == 200
        exp = exp_resp.json()
        assert exp["card_count"] == 2
        assert exp["media_count"] == 2  # MDD word audio + TTS sentence audio
        assert set(exp["decks"]) == {"AnkiLoom::EN", "AnkiLoom::JA"}
        assert exp["batch_id"]
        assert exp["download_url"] == f"/api/anki/exports/{exp['batch_id']}/download"

        # Option A: exported proposals transitioned to SYNCED and left APPROVED queue
        q_approved = client.get("/api/proposals?status=APPROVED").json()
        assert len(q_approved["items"]) == 0
        q_synced = client.get("/api/proposals?status=SYNCED").json()
        assert len(q_synced["items"]) == 2

        # Re-importing ephemeral is deduplicated via synced_headwords
        dup = client.post("/api/intake/paste", json={"text": "ephemeral", "lang": "en"}).json()
        assert dup["imported_count"] == 0
        assert dup["skipped_duplicate_count"] == 1

        # List & download APKG batch
        hist = client.get("/api/anki/exports").json()["items"]
        assert len(hist) == 1
        assert hist[0]["batch_id"] == exp["batch_id"]
        assert hist[0]["file_exists"] is True

        dl = client.get(exp["download_url"])
        assert dl.status_code == 200
        assert exp["filename"] in dl.headers.get("content-disposition", "")

        # Inspect downloaded ZIP & collection.anki2 SQLite byte-for-byte
        apkg_file = tmp_path / "downloaded.apkg"
        apkg_file.write_bytes(dl.content)
        with zipfile.ZipFile(apkg_file, "r") as zf:
            names = set(zf.namelist())
            assert {"collection.anki2", "media", "0", "1"}.issubset(names)
            media_map = json.loads(zf.read("media").decode("utf-8"))
            assert len(media_map) == 2
            media_by_name = {fname: zf.read(k) for k, fname in media_map.items()}
            assert fake_mp3 in media_by_name.values()

            db_path = tmp_path / "extracted.anki2"
            db_path.write_bytes(zf.read("collection.anki2"))

        conn = sqlite3.connect(str(db_path))
        try:
            col_row = conn.execute("SELECT ver, models, decks FROM col WHERE id = 1").fetchone()
            assert col_row is not None
            assert col_row[0] == 11
            models = json.loads(col_row[1])
            decks = json.loads(col_row[2])

            assert str(ANKILOOM_BASIC_MODEL_ID) in models
            basic_model = models[str(ANKILOOM_BASIC_MODEL_ID)]
            assert basic_model["name"] == ANKILOOM_BASIC_MODEL
            assert [f["name"] for f in basic_model["flds"]] == ANKILOOM_BASIC_FIELDS

            deck_names = {d["name"] for d in decks.values()}
            assert {"Default", "AnkiLoom::EN", "AnkiLoom::JA"}.issubset(deck_names)

            notes_rows = conn.execute("SELECT guid, mid, tags, flds, sfld, csum FROM notes").fetchall()
            assert len(notes_rows) == 2
            en_row = next(r for r in notes_rows if r[4] == "ephemeral")
            assert en_row[1] == ANKILOOM_BASIC_MODEL_ID
            assert "lang::en" in en_row[2]
            fields = en_row[3].split("\x1f")
            assert len(fields) == 11
            assert fields[0] == "ephemeral"
            assert fields[1] == "/ɪˈfem.ər.əl/"
            assert fields[2].startswith("[sound:ankiloom_mdd_")
            assert fields[3] == "adj."
            assert fields[4] == "短暂的"
            assert fields[5] == "Fame is ephemeral."
            assert fields[6] == "名声是短暂的。"
            assert fields[7].startswith("[sound:ankiloom_tts_")
            assert fields[8] == "手写备注"
            assert fields[9] == "词源 Greek ephemeros"
            assert fields[10] == en_id

            card_rows = conn.execute("SELECT nid, did, ord FROM cards").fetchall()
            assert len(card_rows) == 2
        finally:
            conn.close()


def test_hybrid_mode_apkg_skips_reloom_and_prunes_old_batches(tmp_path: Path) -> None:
    cfg = AppConfig(
        storage=StorageConfig(
            sqlite_state_db=str(tmp_path / "wb.db"),
            sqlite_dict_cache_db=str(tmp_path / "cache.db"),
            tts_cache_dir=str(tmp_path / "tts"),
            apkg_export_dir=str(tmp_path / "exports"),
        ),
        tts=TTSConfig(enabled=False),
        anki=AnkiConfig(delivery_mode="hybrid", apkg_history_limit=2),
    )
    app = create_app(cfg, anki_client=_OfflineAnkiClient(cfg.anki))

    with TestClient(app) as client:
        # Insert 1 reloom APPROVED proposal directly via repo to test safety guard
        reloom_prop = CardProposal(
            mode=ProposalMode.RELOOM,
            lang="en",
            status=ProposalStatus.APPROVED,
            anki_note_id=12345,
            selected_fields=SelectedFields(headword="legacy", definition="old"),
        )
        import asyncio

        asyncio.run(app.state.container.workbench_repo.create_proposal(reloom_prop))

        # Exporting with only reloom card skips it safely
        exp0 = client.post("/api/anki/export-apkg").json()
        assert exp0["card_count"] == 0
        assert exp0["skipped_reloom_count"] == 1

        # Create 3 sequential batches to verify pruning at apkg_history_limit=2
        created_batches: list[str] = []
        for idx in range(3):
            r = client.post(
                "/api/intake/paste",
                json={"text": f"word{idx}", "lang": "en", "allow_offline_fallback": True},
            )
            pid = r.json()["proposal_ids"][0]
            client.get(f"/api/proposals/{pid}")
            client.patch(f"/api/proposals/{pid}", json={"definition": f"meaning {idx}"})
            assert client.post(f"/api/proposals/{pid}/approve").status_code == 200
            exp = client.post("/api/anki/export-apkg").json()
            assert exp["card_count"] == 1
            assert exp["skipped_reloom_count"] == 1
            created_batches.append(exp["batch_id"])

        hist = client.get("/api/anki/exports").json()["items"]
        assert len(hist) == 2
        assert [h["batch_id"] for h in hist] == [created_batches[2], created_batches[1]]
        # Oldest batch file pruned from disk
        assert client.get(f"/api/anki/exports/{created_batches[0]}/download").status_code == 404


def test_hybrid_online_apkg_export_aligns_live_eng_model_id_and_fields(tmp_path: Path) -> None:
    """V1.6 M1: Hybrid online APKG export fetches live `eng` schema so model_id & field order match Anki."""
    from ankiloom.config import AnkiMappingConfig

    live_fields = ["id", "lemma", "ipa", "pos", "sense", "example", "extra_unmapped"]
    live_model_id = 1712345678901

    class _LiveEngAnkiClient(AnkiConnectClient):
        async def version(self) -> int:
            return 6

        async def find_notes(self, query: str) -> list[int]:
            return []

        async def model_names_and_ids(self) -> dict[str, int]:
            return {"eng": live_model_id}

        async def model_field_names(self, model_name: str) -> list[str]:
            assert model_name == "eng"
            return list(live_fields)

        async def model_templates(self, model_name: str) -> dict[str, dict[str, str]]:
            assert model_name == "eng"
            return {
                "EngCard": {
                    "Front": "<div class='live-eng'>{{lemma}}</div>",
                    "Back": "{{FrontSide}}<hr><div class='live-sense'>{{sense}}</div>",
                }
            }

        async def model_styling(self, model_name: str) -> str:
            assert model_name == "eng"
            return ".live-eng { font-size: 32px; }"

    schema_cache_dir = tmp_path / "anki_schema"
    cfg = AppConfig(
        storage=StorageConfig(
            sqlite_state_db=str(tmp_path / "wb_live.db"),
            sqlite_dict_cache_db=str(tmp_path / "cache_live.db"),
            tts_cache_dir=str(tmp_path / "tts_live"),
            apkg_export_dir=str(tmp_path / "exports_live"),
            anki_schema_cache_dir=str(schema_cache_dir),
        ),
        tts=TTSConfig(enabled=False),
        anki=AnkiConfig(
            delivery_mode="hybrid",
            mappings={
                "en": AnkiMappingConfig(
                    deck="英语",
                    note_type="eng",
                    dedup_field="id",
                    headword_field="lemma",
                    fields={
                        "id": "{{ proposal.proposal_id }}",
                        "lemma": "{{ selected_fields.headword }}",
                        "ipa": "{{ selected_fields.ipa }}",
                        "pos": "{{ selected_fields.pos }}",
                        "sense": "{{ selected_fields.definition }}",
                        "example": "{{ selected_fields.example_text }}",
                    },
                )
            },
        ),
    )
    app = create_app(cfg, anki_client=_LiveEngAnkiClient(cfg.anki))

    with TestClient(app) as client:
        r = client.post("/api/intake/paste", json={"text": "ephemeral", "lang": "en"})
        assert r.status_code == 200
        pid = r.json()["proposal_ids"][0]
        client.get(f"/api/proposals/{pid}")
        client.patch(f"/api/proposals/{pid}", json={"pos": "adj.", "definition": "短暂的"})
        assert client.post(f"/api/proposals/{pid}/approve").status_code == 200

        exp = client.post("/api/anki/export-apkg").json()
        assert exp["card_count"] == 1
        assert "Anki 实时 `eng`（model_id 精确对齐）" in exp["message"]

        # Cache file data/anki_schema/eng.json was written atomically
        cached_file = schema_cache_dir / "eng.json"
        assert cached_file.is_file()
        cached_json = json.loads(cached_file.read_text(encoding="utf-8"))
        assert cached_json["model_id"] == live_model_id
        assert cached_json["fields"] == live_fields

        dl = client.get(exp["download_url"])
        apkg_file = tmp_path / "live_eng.apkg"
        apkg_file.write_bytes(dl.content)

    with zipfile.ZipFile(apkg_file, "r") as zf:
        db_path = tmp_path / "live_eng.anki2"
        db_path.write_bytes(zf.read("collection.anki2"))

    conn = sqlite3.connect(str(db_path))
    try:
        models = json.loads(conn.execute("SELECT models FROM col WHERE id = 1").fetchone()[0])
        assert str(live_model_id) in models
        eng_model = models[str(live_model_id)]
        assert eng_model["name"] == "eng"
        assert [f["name"] for f in eng_model["flds"]] == live_fields
        assert eng_model["tmpls"][0]["qfmt"] == "<div class='live-eng'>{{lemma}}</div>"
        assert eng_model["css"] == ".live-eng { font-size: 32px; }"

        note_row = conn.execute("SELECT mid, flds FROM notes").fetchone()
        assert note_row[0] == live_model_id
        flds = note_row[1].split("\x1f")
        assert len(flds) == len(live_fields)
        assert flds[1] == "ephemeral"
        assert flds[4] == "短暂的"
        assert flds[6] == ""
    finally:
        conn.close()
