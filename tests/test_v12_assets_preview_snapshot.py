from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from ankiloom.anki.client import AnkiConnectClient
from ankiloom.api.app import create_app
from ankiloom.config import (
    AnkiConfig,
    AnkiMappingConfig,
    AnkiPreviewConfig,
    AppConfig,
    DictionariesConfig,
    DictionarySourceConfig,
    LanguageDictionariesConfig,
    StorageConfig,
)
from ankiloom.db.connection import open_sqlite_sync
from ankiloom.dict_engine.raw_index import RAW_INDEX_SCHEMA
from ankiloom.models import utc_now_iso


def _make_raw_sqlite(
    db_path: Path, entries: dict[str, str], media: dict[str, bytes] | None = None
) -> None:
    with open_sqlite_sync(db_path, read_only=False) as conn:
        conn.executescript(RAW_INDEX_SCHEMA)
        conn.executemany(
            "INSERT INTO entries (key, key_lower, html) VALUES (?, ?, ?)",
            [(k, k.lower(), v) for k, v in entries.items()],
        )
        if media:
            conn.executemany(
                "INSERT INTO media (path_lower, raw_path, data) VALUES (?, ?, ?)",
                [(k.lower(), k, v) for k, v in media.items()],
            )
        conn.executemany(
            "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
            [("entry_count", str(len(entries))), ("built_at", utc_now_iso())],
        )
        conn.commit()


@pytest.mark.asyncio
async def test_companion_dict_css_js_assets_traversal_guard_and_mdd_fallback(
    tmp_path: Path,
) -> None:
    assets_dir = tmp_path / "dict_assets"
    assets_dir.mkdir()
    (assets_dir / "style.css").write_text(".head { color: crimson; }", encoding="utf-8")
    (assets_dir / "helper.js").write_text("window.__dictLoaded = true;", encoding="utf-8")
    secret_file = tmp_path / "secret.txt"
    secret_file.write_text("DO_NOT_LEAK", encoding="utf-8")

    dict_db = tmp_path / "styled.sqlite"
    _make_raw_sqlite(
        dict_db,
        {"record": '<div class="head">record</div>'},
        media={"mdd_only.css": b".mdd-rule { font-weight: bold; }"},
    )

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
                            id="styled_dict",
                            label="Styled Dict",
                            tier="L2_CSS",
                            raw_sqlite_path=str(dict_db),
                            assets_dir=str(assets_dir),
                        )
                    ]
                )
            }
        ),
    )

    def online_anki(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"result": [], "error": None})

    app = create_app(
        cfg,
        config_path=tmp_path / "config.local.yaml",
        anki_client=AnkiConnectClient(
            cfg.anki, http_client=httpx.AsyncClient(transport=httpx.MockTransport(online_anki))
        ),
    )
    await app.state.container.workbench_repo.init_db()
    await app.state.container.cache_repo.init_db()

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        pid = (await client.post("/api/intake/paste", json={"text": "record"})).json()[
            "proposal_ids"
        ][0]
        await client.get(f"/api/proposals/{pid}")

        raw_res = await client.get(f"/api/proposals/{pid}/raw-html")
        assert raw_res.status_code == 200
        entry = raw_res.json()["entries"][0]
        assert entry["css_urls"] == ["/api/dicts/styled_dict/assets/style.css"]
        assert entry["js_urls"] == ["/api/dicts/styled_dict/assets/helper.js"]

        css_res = await client.get("/api/dicts/styled_dict/assets/style.css")
        assert css_res.status_code == 200
        assert "text/css" in css_res.headers["content-type"]
        assert "crimson" in css_res.text

        js_res = await client.get("/api/dicts/styled_dict/assets/helper.js")
        assert js_res.status_code == 200
        assert "javascript" in js_res.headers["content-type"]

        # MDD-packed asset fallback works
        mdd_res = await client.get("/api/dicts/styled_dict/assets/mdd_only.css")
        assert mdd_res.status_code == 200
        assert b"mdd-rule" in mdd_res.content

        # Path traversal strictly blocked (403 or 404, never leaks secret)
        traversal = await client.get("/api/dicts/styled_dict/assets/..%2Fsecret.txt")
        assert traversal.status_code in (403, 404)
        assert "DO_NOT_LEAK" not in traversal.text


@pytest.mark.asyncio
async def test_custom_anki_preview_template_config_anki_live_and_builtin_fallback(
    tmp_path: Path,
) -> None:
    tpl_dir = tmp_path / "templates"
    tpl_dir.mkdir()
    (tpl_dir / "front.html").write_text("<div class='my-front'>{{Word}}</div>", encoding="utf-8")
    (tpl_dir / "card.css").write_text(".my-front { color: teal; }", encoding="utf-8")

    def mock_anki(request: httpx.Request) -> httpx.Response:
        body = request.read().decode("utf-8")
        if '"modelTemplates"' in body:
            return httpx.Response(
                200,
                json={
                    "result": {
                        "Card 1": {
                            "Front": "<h1>{{Word}}</h1>",
                            "Back": "{{FrontSide}}<p>{{Meaning}}</p>",
                        }
                    },
                    "error": None,
                },
            )
        if '"modelStyling"' in body:
            return httpx.Response(200, json={"result": {"css": "h1 { color: purple; }"}, "error": None})
        return httpx.Response(200, json={"result": [], "error": None})

    cfg = AppConfig(
        storage=StorageConfig(
            sqlite_state_db=str(tmp_path / "wb.db"),
            sqlite_dict_cache_db=str(tmp_path / "cache.db"),
            tts_cache_dir=str(tmp_path / "tts"),
            local_media_dir=str(tmp_path / "media"),
        ),
        anki=AnkiConfig(
            mappings={
                "en": AnkiMappingConfig(
                    deck="My::EN",
                    note_type="Custom_EN",
                    preview=AnkiPreviewConfig(
                        card_name="MyFront",
                        front_file=str(tpl_dir / "front.html"),
                        back="{{FrontSide}}<div class='my-back'>{{Meaning}}</div>",
                        css_file=str(tpl_dir / "card.css"),
                    ),
                ),
                "ja": AnkiMappingConfig(
                    deck="My::JA",
                    note_type="Live_Anki_JA",
                ),
                "fr": AnkiMappingConfig(
                    deck="My::FR",
                    note_type="AnkiLoom_Basic",
                ),
            }
        ),
    )

    app = create_app(
        cfg,
        config_path=tmp_path / "config.local.yaml",
        anki_client=AnkiConnectClient(
            cfg.anki, http_client=httpx.AsyncClient(transport=httpx.MockTransport(mock_anki))
        ),
    )
    await app.state.container.workbench_repo.init_db()
    await app.state.container.cache_repo.init_db()

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        # 1. Explicit YAML preview config (inline + file)
        en_tpl = (await client.get("/api/anki/preview-template?lang=en")).json()
        assert en_tpl["source"] == "config"
        assert en_tpl["card_name"] == "MyFront"
        assert "my-front" in en_tpl["front"]
        assert "teal" in en_tpl["css"]

        # 2. Live AnkiConnect fetch for non-builtin note_type without YAML preview
        ja_tpl = (await client.get("/api/anki/preview-template?lang=ja")).json()
        assert ja_tpl["source"] == "anki"
        assert ja_tpl["card_name"] == "Card 1"
        assert "<h1>{{Word}}</h1>" in ja_tpl["front"]
        assert "purple" in ja_tpl["css"]

        # 3. Built-in AnkiLoom_Basic fallback
        fr_tpl = (await client.get("/api/anki/preview-template?lang=fr")).json()
        assert fr_tpl["source"] == "builtin"
        assert "al-word" in fr_tpl["front"]

        # 4. Preview fields endpoint renders live overrides through AnkiFieldMapper
        pid = (await client.post("/api/intake/paste", json={"text": "apple"})).json()[
            "proposal_ids"
        ][0]
        pf = await client.post(
            f"/api/proposals/{pid}/preview-fields",
            json={"definition": "实时编辑的释义", "ipa": "/ˈæp.əl/"},
        )
        assert pf.status_code == 200
        assert pf.json()["fields"]["Word"] == "apple"
        assert pf.json()["fields"]["Meaning"] == "实时编辑的释义"
        assert pf.json()["fields"]["IPA"] == "/ˈæp.əl/"


@pytest.mark.asyncio
async def test_snapshot_export_supports_custom_export_dir(tmp_path: Path) -> None:
    default_dir = tmp_path / "default_snaps"
    custom_dir = tmp_path / "custom_snaps"

    def mock_anki(request: httpx.Request) -> httpx.Response:
        body = request.read().decode("utf-8")
        if '"findNotes"' in body:
            return httpx.Response(200, json={"result": [101], "error": None})
        if '"notesInfo"' in body:
            return httpx.Response(
                200,
                json={
                    "result": [
                        {
                            "noteId": 101,
                            "modelName": "AnkiLoom_Basic",
                            "tags": ["ankiloom"],
                            "fields": {"Word": {"value": "apple"}},
                        }
                    ],
                    "error": None,
                },
            )
        return httpx.Response(200, json={"result": [], "error": None})

    cfg = AppConfig(
        storage=StorageConfig(
            snapshot_export_dir=str(default_dir),
            sqlite_state_db=str(tmp_path / "wb.db"),
            sqlite_dict_cache_db=str(tmp_path / "cache.db"),
            tts_cache_dir=str(tmp_path / "tts"),
            local_media_dir=str(tmp_path / "media"),
        )
    )

    app = create_app(
        cfg,
        config_path=tmp_path / "config.local.yaml",
        anki_client=AnkiConnectClient(
            cfg.anki, http_client=httpx.AsyncClient(transport=httpx.MockTransport(mock_anki))
        ),
    )
    await app.state.container.workbench_repo.init_db()
    await app.state.container.cache_repo.init_db()

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        # Custom directory overrides configured default
        res = await client.post("/api/snapshot/export", json={"export_dir": str(custom_dir)})
        assert res.status_code == 200
        out_path = Path(res.json()["file_path"])
        assert out_path.parent == custom_dir
        assert out_path.is_file()

        # Empty body still falls back cleanly to configured snapshot_export_dir
        res_default = await client.post("/api/snapshot/export")
        assert res_default.status_code == 200
        assert Path(res_default.json()["file_path"]).parent == default_dir


@pytest.mark.asyncio
async def test_yaml_anki_only_hot_reload_updates_preview_sync_and_intake(
    tmp_path: Path,
) -> None:
    """Modifying ONLY the `anki` section via PUT /api/config/raw must hot-reload:
    - GET /api/anki/preview-template (deck, note_type, source, front/back/css, fields)
    - POST /api/proposals/{id}/preview-fields (including built-in AnkiLoom_Basic & custom Jinja2)
    - IntakeService dedup_mode & deck queries
    - AnkiSyncService reloom_flag, deck/note_type/tags/fields push, and reloom_updatable_fields
    - SnapshotExporter target deck
    """
    import json as _json

    calls: list[tuple[str, dict]] = []
    notes_store: dict[int, dict] = {
        501: {
            "noteId": 501,
            "modelName": "AnkiLoom_Basic",
            "tags": ["ankiloom", "lang::en"],
            "fields": {
                "Word": {"value": "apple", "order": 0},
                "IPA": {"value": "/old/", "order": 1},
                "Meaning": {"value": "old meaning", "order": 2},
                "Notes": {"value": "KEEP USER NOTES", "order": 3},
            },
            "cards": [901],
        }
    }
    cards_store: dict[int, dict] = {
        901: {"cardId": 901, "note": 501, "deckName": "Reloaded::EN", "flags": 3},
    }

    def mock_anki(request: httpx.Request) -> httpx.Response:
        body = _json.loads(request.content.decode("utf-8"))
        action = body["action"]
        params = body.get("params") or {}
        calls.append((action, params))
        if action == "version":
            return httpx.Response(200, json={"result": 6, "error": None})
        if action == "deckNames":
            return httpx.Response(200, json={"result": ["AnkiLoom::EN", "Reloaded::EN"], "error": None})
        if action == "modelNames":
            return httpx.Response(200, json={"result": ["AnkiLoom_Basic", "Custom_Live"], "error": None})
        if action == "findNotes":
            q = params.get("query", "")
            if q == "flag:3":
                return httpx.Response(200, json={"result": [501], "error": None})
            if 'deck:"Reloaded::EN"' in q and ("apple" in q.lower() or q == 'deck:"Reloaded::EN"'):
                return httpx.Response(200, json={"result": [501], "error": None})
            return httpx.Response(200, json={"result": [], "error": None})
        if action == "notesInfo":
            return httpx.Response(
                200,
                json={
                    "result": [notes_store[nid] for nid in params.get("notes", []) if nid in notes_store],
                    "error": None,
                },
            )
        if action == "cardsInfo":
            return httpx.Response(
                200,
                json={
                    "result": [cards_store[cid] for cid in params.get("cards", []) if cid in cards_store],
                    "error": None,
                },
            )
        if action == "addNote":
            return httpx.Response(200, json={"result": 777, "error": None})
        if action == "updateNoteFields":
            return httpx.Response(200, json={"result": None, "error": None})
        if action == "setSpecificValueOfCard":
            return httpx.Response(200, json={"result": [True], "error": None})
        return httpx.Response(200, json={"result": None, "error": None})

    cfg_path = tmp_path / "config.local.yaml"
    cfg = AppConfig(
        storage=StorageConfig(
            snapshot_export_dir=str(tmp_path / "snaps"),
            sqlite_state_db=str(tmp_path / "wb.db"),
            sqlite_dict_cache_db=str(tmp_path / "cache.db"),
            tts_cache_dir=str(tmp_path / "tts"),
            local_media_dir=str(tmp_path / "media"),
        ),
        anki=AnkiConfig(
            reloom_flag=2,
            auto_provision=False,
            mappings={
                "en": AnkiMappingConfig(
                    deck="AnkiLoom::EN",
                    note_type="AnkiLoom_Basic",
                    dedup_mode="strict",
                )
            },
        ),
    )

    app = create_app(
        cfg,
        config_path=cfg_path,
        anki_client=AnkiConnectClient(
            cfg.anki, http_client=httpx.AsyncClient(transport=httpx.MockTransport(mock_anki))
        ),
    )
    await app.state.container.workbench_repo.init_db()
    await app.state.container.cache_repo.init_db()

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        # Initial intake & baseline built-in preview
        pid = (await client.post("/api/intake/paste", json={"text": "apple\tinitial hint"})).json()[
            "proposal_ids"
        ][0]
        tpl_before = (await client.get("/api/anki/preview-template?lang=en")).json()
        assert tpl_before["source"] == "builtin"
        assert tpl_before["deck"] == "AnkiLoom::EN"

        pf_before = (
            await client.post(
                f"/api/proposals/{pid}/preview-fields",
                json={"definition": "苹果", "ipa": "/ˈæp.əl/"},
            )
        ).json()
        assert pf_before["fields"]["Word"] == "apple"
        assert pf_before["fields"]["Meaning"] == "苹果"

        # 1. Edit ONLY `anki` section in YAML (keep built-in AnkiLoom_Basic, update fields/deck/reloom_flag/dedup_mode)
        reloaded_yaml = f"""version: "1.2"
storage:
  snapshot_export_dir: "{(tmp_path / 'snaps').as_posix()}"
  sqlite_state_db: "{(tmp_path / 'wb.db').as_posix()}"
  sqlite_dict_cache_db: "{(tmp_path / 'cache.db').as_posix()}"
  tts_cache_dir: "{(tmp_path / 'tts').as_posix()}"
  local_media_dir: "{(tmp_path / 'media').as_posix()}"
anki:
  connect_url: "http://127.0.0.1:8765"
  api_version: 6
  reloom_flag: 3
  auto_provision: false
  mappings:
    en:
      deck: "Reloaded::EN"
      note_type: "AnkiLoom_Basic"
      dedup_field: "Word"
      dedup_mode: "warn"
      tags: ["ankiloom", "reloaded"]
      fields:
        Word: "★ {{{{ selected_fields.headword }}}}"
        IPA: "{{{{ selected_fields.ipa }}}}"
        WordAudio: "{{{{ selected_fields.word_audio_uri | to_anki_sound }}}}"
        Meaning: "[EN] {{{{ selected_fields.definition }}}}"
        Sentence: "{{{{ selected_fields.example_text }}}}"
        SentenceTrans: "{{{{ selected_fields.example_translation }}}}"
        SentenceAudio: "{{{{ selected_fields.example_audio_uri | to_anki_sound }}}}"
        Notes: "HINT: {{{{ proposal.context_hint or '' }}}}"
      reloom_updatable_fields:
        - "Meaning"
"""
        put_res = await client.put("/api/config/raw", json={"content": reloaded_yaml})
        assert put_res.status_code == 200

        # Verify preview-template & preview-fields reflect new deck & fields immediately (even on builtin!)
        tpl_after = (await client.get("/api/anki/preview-template?lang=en")).json()
        assert tpl_after["source"] == "builtin"
        assert tpl_after["deck"] == "Reloaded::EN"
        assert tpl_after["fields"]["Word"].startswith("★")

        pf_after = (
            await client.post(
                f"/api/proposals/{pid}/preview-fields",
                json={"definition": "苹果", "ipa": "/ˈæp.əl/"},
            )
        ).json()
        assert pf_after["deck"] == "Reloaded::EN"
        assert pf_after["fields"]["Word"] == "★ apple"
        assert pf_after["fields"]["Meaning"] == "[EN] 苹果"
        assert pf_after["fields"]["Notes"] == "HINT: initial hint"

        # Verify IntakeService immediately uses updated dedup_mode="warn" & queries deck="Reloaded::EN"
        warn_intake = (await client.post("/api/intake/paste", json={"text": "apple"})).json()
        assert warn_intake["imported_count"] == 1
        assert warn_intake["duplicate_warning_count"] == 1
        assert any(
            action == "findNotes" and 'deck:"Reloaded::EN"' in params.get("query", "")
            for action, params in calls
        )

        # Verify AnkiSyncService.pull_flagged immediately queries new reloom_flag=3
        pull_res = (await client.post("/api/anki/pull-flagged")).json()
        assert pull_res["imported_count"] == 1
        assert any(
            action == "findNotes" and params.get("query") == "flag:3" for action, params in calls
        )
        reloom_pid = pull_res["proposal_ids"][0]

        # Approve both create proposal and reloom proposal -> push verifies new deck/tags/fields & reloom whitelist
        await client.patch(f"/api/proposals/{pid}", json={"definition": "红苹果"})
        assert (await client.post(f"/api/proposals/{pid}/approve")).status_code == 200
        await client.patch(
            f"/api/proposals/{reloom_pid}",
            json={"ipa": "/new/", "definition": "更新义项"},
        )
        assert (await client.post(f"/api/proposals/{reloom_pid}/approve")).status_code == 200

        push_res = (await client.post("/api/anki/push")).json()
        assert push_res["pushed_count"] == 2
        add_calls = [params["note"] for action, params in calls if action == "addNote"]
        assert add_calls[-1]["deckName"] == "Reloaded::EN"
        assert add_calls[-1]["tags"] == ["ankiloom", "reloaded"]
        assert add_calls[-1]["fields"]["Word"] == "★ apple"
        assert add_calls[-1]["fields"]["Meaning"] == "[EN] 红苹果"
        assert add_calls[-1]["options"]["allowDuplicate"] is True

        upd_calls = [params["note"] for action, params in calls if action == "updateNoteFields"]
        # Only `Meaning` is in updated reloom_updatable_fields; IPA and Notes must be untouched!
        assert list(upd_calls[-1]["fields"].keys()) == ["Meaning"]
        assert upd_calls[-1]["fields"]["Meaning"] == "[EN] 更新义项"

        # Verify SnapshotExporter immediately reads new deck="Reloaded::EN"
        snap_res = (await client.post("/api/snapshot/export")).json()
        assert snap_res["decks"] == ["Reloaded::EN"]
        assert snap_res["note_count"] == 1

        # 2. Edit YAML to add custom `preview` & custom `note_type` -> preview-template switches to source="config"
        custom_preview_yaml = reloaded_yaml + """      preview:
        card_name: "CustomHot"
        front: "<div class='hot'>{{Word}}</div>"
        back: "{{FrontSide}}<div class='hot-m'>{{Meaning}}</div>"
        css: ".hot { color: orange; }"
"""
        put_res2 = await client.put("/api/config/raw", json={"content": custom_preview_yaml})
        assert put_res2.status_code == 200
        tpl_custom = (await client.get("/api/anki/preview-template?lang=en")).json()
        assert tpl_custom["source"] == "config"
        assert tpl_custom["card_name"] == "CustomHot"
        assert "hot-m" in tpl_custom["back"]
        assert "orange" in tpl_custom["css"]
