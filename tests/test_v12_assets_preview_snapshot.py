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
