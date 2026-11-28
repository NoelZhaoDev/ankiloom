from __future__ import annotations

import json
import sqlite3
import zipfile
from pathlib import Path

from fastapi.testclient import TestClient

from ankiloom.anki.client import AnkiConnectClient, AnkiOfflineError
from ankiloom.api.app import create_app
from ankiloom.config import (
    AnkiConfig,
    AnkiMappingConfig,
    AppConfig,
    AuthConfig,
    DictionariesConfig,
    DictionarySourceConfig,
    FieldPriorityConfig,
    FieldTransformConfig,
    LanguageDictionariesConfig,
    RegexReplaceRule,
    StorageConfig,
    TTSConfig,
)
from ankiloom.dict_engine.raw_index import build_raw_sqlite
from ankiloom.dict_engine.tier_l2 import L2CssParser
from tests.helpers.mdict_fixture import write_synthetic_mdd, write_synthetic_mdx


class _OfflineAnkiClient(AnkiConnectClient):
    async def version(self) -> int:
        raise AnkiOfflineError("offline")

    async def find_notes(self, query: str) -> list[int]:
        raise AnkiOfflineError("offline")


def test_bug1_and_bug2_scoped_tickets_for_sandboxed_assets_media_range_and_download(
    tmp_path: Path,
) -> None:
    assets_dir = tmp_path / "assets"
    assets_dir.mkdir()
    (assets_dir / "dict.css").write_text("body { color: #111; }", encoding="utf-8")
    (assets_dir / "dict.js").write_text("console.log('ok');", encoding="utf-8")
    (assets_dir / "icon.png").write_bytes(b"\x89PNG\r\n\x1a\nFAKE")

    mdx_path = tmp_path / "d1.mdx"
    mdd_path = tmp_path / "d1.mdd"
    audio_bytes = b"ID3\x03\x00\x00\x00\x00\x00\x00" + b"0123456789ABCDEF" * 4
    write_synthetic_mdx(
        mdx_path,
        [
            (
                "hello",
                '<div class="head"><span class="ipa">/həˈləʊ/</span>'
                '<a class="aud" href="sound://hello.mp3">play</a></div>'
                '<div class="sense"><span class="def">greeting</span></div>',
            )
        ],
    )
    write_synthetic_mdd(mdd_path, [("hello.mp3", audio_bytes)])
    sq_path = tmp_path / "d1.sqlite"
    build_raw_sqlite(mdx_path, sq_path, mdd_paths=[mdd_path])

    secret = "cloud-secret-999"
    cfg = AppConfig(
        storage=StorageConfig(
            sqlite_state_db=str(tmp_path / "wb.db"),
            sqlite_dict_cache_db=str(tmp_path / "cache.db"),
            tts_cache_dir=str(tmp_path / "tts"),
            apkg_export_dir=str(tmp_path / "exports"),
        ),
        tts=TTSConfig(enabled=False),
        auth=AuthConfig(api_token=secret),
        anki=AnkiConfig(delivery_mode="apkg"),
        dictionaries=DictionariesConfig.model_validate(
            {
                "en": LanguageDictionariesConfig(
                    sources=[
                        DictionarySourceConfig(
                            id="d1",
                            label="D1",
                            tier="L2_CSS",
                            trigger_mode="always",
                            raw_sqlite_path=str(sq_path),
                            assets_dir=str(assets_dir),
                            selectors={
                                "entry_head": ".head",
                                "ipa": ".ipa",
                                "word_audio": "a.aud[href^='sound://']",
                                "sense_block": ".sense",
                                "definition": ".def",
                            },
                        )
                    ],
                    field_priority=FieldPriorityConfig(
                        ipa=["d1"], word_audio=["d1"], definition=["d1"]
                    ),
                )
            }
        ),
    )
    app = create_app(cfg, anki_client=_OfflineAnkiClient(cfg.anki))

    with TestClient(app) as client:
        login = client.post("/api/auth/login", json={"token": secret})
        assert login.status_code == 200
        media_ticket = login.json()["media_ticket"]
        assert media_ticket
        assert secret not in media_ticket  # Never leaks master token

        # Create & enrich proposal
        r_in = client.post("/api/intake/capture", json={"headword": "hello"})
        pid = r_in.json()["proposal_id"]
        prop = client.get(f"/api/proposals/{pid}").json()
        word_uri = prop["selected_fields"]["word_audio_uri"]
        assert word_uri == "mdd://d1/hello.mp3"

        # Bug #1: raw-html returns path-signed companion URLs that work WITHOUT cookies (opaque iframe!)
        raw_resp = client.get(f"/api/proposals/{pid}/raw-html")
        assert raw_resp.status_code == 200
        entry = raw_resp.json()["entries"][0]
        assert "/s/" in entry["asset_base_url"]
        assert len(entry["css_urls"]) == 1 and "/s/" in entry["css_urls"][0]
        assert len(entry["js_urls"]) == 1 and "/s/" in entry["js_urls"][0]

        # Approve & export APKG while authenticated, then clear cookies to simulate opaque-origin / CoreMedia
        assert client.post(f"/api/proposals/{pid}/approve").status_code == 200
        exp = client.post("/api/anki/export-apkg").json()
        dl_url = exp["download_url"]

        client.cookies.clear()

        # Completely anonymous requests (simulating sandbox="allow-scripts" opaque origin) succeed!
        css_res = client.get(entry["css_urls"][0])
        assert css_res.status_code == 200
        assert "color: #111" in css_res.text

        js_res = client.get(entry["js_urls"][0])
        assert js_res.status_code == 200
        assert "console.log" in js_res.text

        # Relative image resolved against <base href=asset_base_url> also works!
        img_res = client.get(f"{entry['asset_base_url']}icon.png")
        assert img_res.status_code == 200
        assert img_res.content.startswith(b"\x89PNG")

        # Tampered ticket or unsigned asset URL stays 401
        assert client.get("/api/dicts/d1/assets/dict.css").status_code == 401
        assert client.get("/api/dicts/d1/s/9999999999.badticket/assets/dict.css").status_code == 401

        # Bug #2: Anonymous mobile CoreMedia <audio> request with ?mt= succeeds + supports HTTP Range 206!
        assert client.get(f"/api/media/stream?uri={word_uri}").status_code == 401
        media_full = client.get(f"/api/media/stream?uri={word_uri}&mt={media_ticket}")
        assert media_full.status_code == 200
        assert media_full.headers.get("accept-ranges") == "bytes"
        assert media_full.content == audio_bytes

        media_range = client.get(
            f"/api/media/stream?uri={word_uri}&mt={media_ticket}",
            headers={"Range": "bytes=0-9"},
        )
        assert media_range.status_code == 206
        assert media_range.headers.get("content-range") == f"bytes 0-9/{len(audio_bytes)}"
        assert media_range.content == audio_bytes[:10]

        # APKG download via ?mt= also succeeds without cookies (iOS Safari download manager)
        assert client.get(dl_url).status_code == 401
        dl_ok = client.get(f"{dl_url}?mt={media_ticket}")
        assert dl_ok.status_code == 200


def test_bug3_custom_note_type_apkg_field_aware_fallback_and_exported_schema(
    tmp_path: Path,
) -> None:
    custom_fields = {
        "id": "{{ proposal.proposal_id }}",
        "lemma": "{{ selected_fields.headword }}",
        "ipa": "{{ selected_fields.ipa }}",
        "pos": "{{ selected_fields.pos }}",
        "sense": "{{ selected_fields.definition }}",
        "example": "{{ selected_fields.example_text }}",
        "notes": "{{ selected_fields.extra.notes or '' }}",
    }

    # Case A: Custom note_type WITHOUT schema_file -> generates field-aware templates (NOT {{Word}}/{{Meaning}})
    cfg_no_schema = AppConfig(
        storage=StorageConfig(
            sqlite_state_db=str(tmp_path / "wb_a.db"),
            sqlite_dict_cache_db=str(tmp_path / "cache_a.db"),
            tts_cache_dir=str(tmp_path / "tts_a"),
            apkg_export_dir=str(tmp_path / "exports_a"),
        ),
        tts=TTSConfig(enabled=False),
        anki=AnkiConfig(
            delivery_mode="apkg",
            mappings={
                "en": AnkiMappingConfig(
                    deck="英语",
                    note_type="eng",
                    dedup_field="id",
                    headword_field="lemma",
                    fields=custom_fields,
                )
            },
        ),
    )
    app_a = create_app(cfg_no_schema, anki_client=_OfflineAnkiClient(cfg_no_schema.anki))
    with TestClient(app_a) as client:
        tpl = client.get("/api/anki/preview-template?lang=en").json()
        assert "{{lemma}}" in tpl["front"]
        assert "{{Word}}" not in tpl["front"]
        assert "{{sense}}" in tpl["back"]
        assert "{{Meaning}}" not in tpl["back"]

        pid = client.post("/api/intake/capture", json={"headword": "alter"}).json()["proposal_id"]
        client.get(f"/api/proposals/{pid}")
        client.patch(f"/api/proposals/{pid}", json={"pos": "verb", "definition": "改变"})
        client.post(f"/api/proposals/{pid}/approve")
        exp = client.post("/api/anki/export-apkg").json()
        dl = client.get(exp["download_url"])
        apkg_a = tmp_path / "a.apkg"
        apkg_a.write_bytes(dl.content)

    with zipfile.ZipFile(apkg_a, "r") as zf:
        db_a = tmp_path / "a.anki2"
        db_a.write_bytes(zf.read("collection.anki2"))
    conn_a = sqlite3.connect(str(db_a))
    try:
        models_a = json.loads(conn_a.execute("SELECT models FROM col WHERE id = 1").fetchone()[0])
        model_a = next(iter(models_a.values()))
        assert model_a["name"] == "eng"
        assert "{{lemma}}" in model_a["tmpls"][0]["qfmt"]
        assert "{{Word}}" not in model_a["tmpls"][0]["qfmt"]
        assert "{{sense}}" in model_a["tmpls"][0]["afmt"]
    finally:
        conn_a.close()

    # Case B: Custom note_type WITH schema_file -> exact model_id, exact full ordered fields, templates & CSS
    schema_path = tmp_path / "anki_schema_eng.json"
    schema_payload = {
        "model_name": "eng",
        "model_id": 1684210938123,
        "fields": ["id", "lemma", "ipa", "pos", "sense", "example", "notes", "source", "extra_unmapped"],
        "templates": [
            {
                "Name": "EngRecognition",
                "Front": "<div class='my-eng-front'>{{lemma}}</div>",
                "Back": "{{FrontSide}}<hr><div class='my-eng-back'>{{sense}}</div>",
            }
        ],
        "css": ".my-eng-front { font-size: 36px; }",
    }
    schema_path.write_text(json.dumps(schema_payload, ensure_ascii=False), encoding="utf-8")

    cfg_with_schema = AppConfig(
        storage=StorageConfig(
            sqlite_state_db=str(tmp_path / "wb_b.db"),
            sqlite_dict_cache_db=str(tmp_path / "cache_b.db"),
            tts_cache_dir=str(tmp_path / "tts_b"),
            apkg_export_dir=str(tmp_path / "exports_b"),
        ),
        tts=TTSConfig(enabled=False),
        anki=AnkiConfig(
            delivery_mode="apkg",
            mappings={
                "en": AnkiMappingConfig(
                    deck="英语",
                    note_type="eng",
                    dedup_field="id",
                    headword_field="lemma",
                    fields=custom_fields,
                    schema_file=str(schema_path),
                )
            },
        ),
    )
    app_b = create_app(cfg_with_schema, anki_client=_OfflineAnkiClient(cfg_with_schema.anki))
    with TestClient(app_b) as client:
        # Offline preview-template uses schema_file too!
        tpl_b = client.get("/api/anki/preview-template?lang=en").json()
        assert tpl_b["source"] == "config"
        assert tpl_b["card_name"] == "EngRecognition"
        assert "my-eng-front" in tpl_b["front"]

        pid = client.post("/api/intake/capture", json={"headword": "alter"}).json()["proposal_id"]
        client.get(f"/api/proposals/{pid}")
        client.patch(f"/api/proposals/{pid}", json={"pos": "verb", "definition": "改变"})
        client.post(f"/api/proposals/{pid}/approve")
        exp = client.post("/api/anki/export-apkg").json()
        dl = client.get(exp["download_url"])
        apkg_b = tmp_path / "b.apkg"
        apkg_b.write_bytes(dl.content)

    with zipfile.ZipFile(apkg_b, "r") as zf:
        db_b = tmp_path / "b.anki2"
        db_b.write_bytes(zf.read("collection.anki2"))
    conn_b = sqlite3.connect(str(db_b))
    try:
        models_b = json.loads(conn_b.execute("SELECT models FROM col WHERE id = 1").fetchone()[0])
        assert "1684210938123" in models_b
        model_b = models_b["1684210938123"]
        assert model_b["name"] == "eng"
        assert [f["name"] for f in model_b["flds"]] == schema_payload["fields"]
        assert model_b["tmpls"][0]["name"] == "EngRecognition"
        assert model_b["tmpls"][0]["qfmt"] == "<div class='my-eng-front'>{{lemma}}</div>"
        assert model_b["css"] == ".my-eng-front { font-size: 36px; }"

        flds = conn_b.execute("SELECT flds FROM notes").fetchone()[0].split("\x1f")
        assert len(flds) == 9  # Exact full field count including unmapped slots
        assert flds[1] == "alter"
        assert flds[4] == "改变"
        assert flds[8] == ""
    finally:
        conn_b.close()


def test_bug4_dom_aware_pronunciation_pairing_and_exclude_selectors() -> None:
    """Generic DOM-aware pairing handles verb conjugation tables where unique IPA count != unique audio count."""
    verb_html = """
    <top-g>
      <pron-gs>
        <pron-g-blk><a href="sound://alter__gb_1.mp3"><phon>ˈɔːltə(r)</phon></a></pron-g-blk>
        <pron-g-blk><a href="sound://alter__us_4.mp3"><phon>ˈɔːltər</phon></a></pron-g-blk>
      </pron-gs>
      <res-g>
        <vp-g>
          <pron-g-blk><a href="sound://alters__gb_1.mp3"><phon>ˈɔːltəz</phon></a></pron-g-blk>
          <pron-g-blk><a href="sound://alters__us_1.mp3"><phon>ˈɔːltərz</phon></a></pron-g-blk>
          <pron-g-blk><a href="sound://altering__gb_1.mp3"><phon>ˈɔːltərɪŋ</phon></a></pron-g-blk>
          <pron-g-blk><a href="sound://altering__us_1.mp3"><phon>ˈɔːltərɪŋ</phon></a></pron-g-blk>
        </vp-g>
      </res-g>
    </top-g>
    """
    # Without exclude_selectors: 5 unique IPAs vs 6 unique audios -> every audio MUST pair with its exact IPA!
    src_all = DictionarySourceConfig(
        id="dict_verb",
        label="VerbDict",
        tier="L2_CSS",
        raw_sqlite_path="dummy.sqlite",
        selectors={
            "entry_head": "top-g",
            "ipa": "pron-g-blk phon",
            "word_audio": "pron-g-blk > a[href^='sound://']",
        },
        field_transforms={
            "ipa": FieldTransformConfig(
                regex_rules=[RegexReplaceRule(pattern=r"^(?!/)(.+?)(?<!/)$", replace=r"/\1/")]
            )
        },
    )
    parsed_all = L2CssParser().parse(src_all, "alter", verb_html)
    pairs = [(p.value, p.variant, p.audio_uri) for p in parsed_all.pronunciations]
    assert pairs == [
        ("/ˈɔːltə(r)/", "uk", "mdd://dict_verb/alter__gb_1.mp3"),
        ("/ˈɔːltər/", "us", "mdd://dict_verb/alter__us_4.mp3"),
        ("/ˈɔːltəz/", "uk", "mdd://dict_verb/alters__gb_1.mp3"),
        ("/ˈɔːltərz/", "us", "mdd://dict_verb/alters__us_1.mp3"),
        ("/ˈɔːltərɪŋ/", "uk", "mdd://dict_verb/altering__gb_1.mp3"),
        ("/ˈɔːltərɪŋ/", "us", "mdd://dict_verb/altering__us_1.mp3"),
    ]

    # With field_transforms.ipa.exclude_selectors: ["res-g"] -> excludes verb form table cleanly
    src_clean = src_all.model_copy(
        update={
            "field_transforms": {
                "ipa": FieldTransformConfig(
                    exclude_selectors=["res-g"],
                    regex_rules=[RegexReplaceRule(pattern=r"^(?!/)(.+?)(?<!/)$", replace=r"/\1/")],
                )
            }
        }
    )
    parsed_clean = L2CssParser().parse(src_clean, "alter", verb_html)
    assert [(p.value, p.variant, p.audio_uri) for p in parsed_clean.pronunciations] == [
        ("/ˈɔːltə(r)/", "uk", "mdd://dict_verb/alter__gb_1.mp3"),
        ("/ˈɔːltər/", "us", "mdd://dict_verb/alter__us_4.mp3"),
    ]
