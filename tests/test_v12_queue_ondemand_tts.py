from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from ankiloom.anki.client import AnkiConnectClient
from ankiloom.api.app import create_app
from ankiloom.config import (
    AppConfig,
    DictionariesConfig,
    DictionarySourceConfig,
    LanguageDictionariesConfig,
    StorageConfig,
)
from ankiloom.dict_engine.tier_l1 import build_l1_json_sqlite
from ankiloom.media.tts import TTSService


def _create_l1_sqlite(db_path: Path, docs: list[dict]) -> None:
    jsonl_path = db_path.with_suffix(".jsonl")
    jsonl_path.write_text(
        "\n".join(json.dumps(d, ensure_ascii=False) for d in docs) + "\n",
        encoding="utf-8",
    )
    build_l1_json_sqlite(jsonl_path, db_path)


@pytest.mark.asyncio
async def test_queue_delete_clear_skipped_preserves_synced_history(tmp_path: Path) -> None:
    cfg = AppConfig(
        storage=StorageConfig(
            sqlite_state_db=str(tmp_path / "wb.db"),
            sqlite_dict_cache_db=str(tmp_path / "cache.db"),
            tts_cache_dir=str(tmp_path / "tts"),
            local_media_dir=str(tmp_path / "media"),
        )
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
    await app.state.container.workbench_repo.record_synced_headword("en", "historical_word", 999)

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        res = await client.post("/api/intake/paste", json={"text": "alpha\nbeta\ngamma"})
        ids = res.json()["proposal_ids"]
        assert len(ids) == 3

        # Skip beta and gamma
        await client.post(f"/api/proposals/{ids[1]}/skip")
        await client.post(f"/api/proposals/{ids[2]}/skip")

        # Delete single proposal alpha
        del_one = await client.delete(f"/api/proposals/{ids[0]}")
        assert del_one.status_code == 200
        assert del_one.json()["deleted"] is True

        # Batch clear SKIPPED
        clear_res = await client.delete("/api/proposals?status=SKIPPED")
        assert clear_res.status_code == 200
        assert clear_res.json()["deleted_count"] == 2

        # Reject batch-deleting SYNCED history
        bad_res = await client.delete("/api/proposals?status=SYNCED")
        assert bad_res.status_code == 400

        # synced_headwords table must remain intact
        known = await app.state.container.workbench_repo.get_known_headwords("en")
        assert "historical_word" in known


@pytest.mark.asyncio
async def test_granular_on_demand_enrich_and_persistent_delete_rollback(tmp_path: Path) -> None:
    main_db = tmp_path / "main.sqlite"
    extra_db = tmp_path / "extra.sqlite"

    _create_l1_sqlite(
        main_db,
        [
            {
                "headword": "bright",
                "lang": "en",
                "pronunciations": [{"text": "/braɪt/"}],
                "senses": [
                    {
                        "definition": "adj. 明亮的",
                        "examples": [{"text": "The sun is bright."}],
                    }
                ],
            }
        ],
    )
    _create_l1_sqlite(
        extra_db,
        [
            {
                "headword": "bright",
                "lang": "en",
                "pronunciations": [{"text": "/braɪt/ (extra)"}],
                "senses": [
                    {
                        "definition": "adj. 聪明的（补充释义）",
                        "examples": [{"text": "She has a bright future."}],
                    }
                ],
            }
        ],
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
                            id="main",
                            label="主词典",
                            tier="L1_JSON",
                            trigger_mode="always",
                            raw_sqlite_path=str(main_db),
                        ),
                        DictionarySourceConfig(
                            id="extra",
                            label="补充词典",
                            tier="L1_JSON",
                            trigger_mode="on_demand",
                            raw_sqlite_path=str(extra_db),
                        ),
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
        pid = (await client.post("/api/intake/paste", json={"text": "bright"})).json()[
            "proposal_ids"
        ][0]
        await client.get(f"/api/proposals/{pid}")

        # 1. Enrich ONLY pronunciations
        r1 = await client.post(
            f"/api/proposals/{pid}/enrich/extra", json={"fields": ["pronunciations"]}
        )
        assert r1.status_code == 200
        body1 = r1.json()
        assert len(body1["added_pronunciations"]) == 1
        assert body1["added_definitions"] == []
        assert body1["added_examples"] == []
        assert body1["proposal"]["parser_trace"]["on_demand_fields"]["extra"] == ["pronunciations"]

        # 2. Enrich definitions next
        r2 = await client.post(
            f"/api/proposals/{pid}/enrich/extra", json={"fields": ["definitions"]}
        )
        assert r2.status_code == 200
        assert len(r2.json()["added_definitions"]) == 1
        assert set(r2.json()["proposal"]["parser_trace"]["on_demand_fields"]["extra"]) == {
            "pronunciations",
            "definitions",
        }

        # 3. Persistently delete ONLY pronunciations -> definitions stay
        d1 = await client.delete(f"/api/proposals/{pid}/enrich/extra?fields=pronunciations")
        assert d1.status_code == 200
        p_after_d1 = d1.json()
        assert all(p["source_dict"] != "extra" for p in p_after_d1["candidates"]["pronunciations"])
        assert any(
            d["source_dict"] == "extra" for d in p_after_d1["candidates"]["definition_items"]
        )
        assert p_after_d1["parser_trace"]["on_demand_fields"]["extra"] == ["definitions"]

        # 4. Delete remaining module -> triggered flips back to False persistently
        d2 = await client.delete(f"/api/proposals/{pid}/enrich/extra?fields=definitions")
        assert d2.status_code == 200
        reloaded = (await client.get(f"/api/proposals/{pid}")).json()
        assert "extra" not in reloaded["parser_trace"]["on_demand_fields"]
        assert reloaded["available_on_demand_dicts"][0]["triggered"] is False
        assert all(d["source_dict"] != "extra" for d in reloaded["candidates"]["definition_items"])


@pytest.mark.asyncio
async def test_tts_preview_and_patch_candidate_update(tmp_path: Path) -> None:
    cfg = AppConfig(
        storage=StorageConfig(
            sqlite_state_db=str(tmp_path / "wb.db"),
            sqlite_dict_cache_db=str(tmp_path / "cache.db"),
            tts_cache_dir=str(tmp_path / "tts"),
            local_media_dir=str(tmp_path / "media"),
        )
    )

    async def fake_synth(_text: str, _voice: str, out_path: Path) -> None:
        out_path.write_bytes(b"ID3fake-mp3-audio-bytes")

    tts = TTSService(cfg.tts, cfg.storage.tts_cache_dir, synthesizer=fake_synth)

    def online_anki(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"result": [], "error": None})

    app = create_app(
        cfg,
        config_path=tmp_path / "config.local.yaml",
        tts_service=tts,
        anki_client=AnkiConnectClient(
            cfg.anki, http_client=httpx.AsyncClient(transport=httpx.MockTransport(online_anki))
        ),
    )
    await app.state.container.workbench_repo.init_db()
    await app.state.container.cache_repo.init_db()

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        preview = await client.post(
            "/api/tts/preview",
            json={"text": "Custom TTS test sentence.", "lang": "en", "voice": "en-US-GuyNeural"},
        )
        assert preview.status_code == 200
        pdata = preview.json()
        assert pdata["voice"] == "en-US-GuyNeural"
        assert pdata["audio_uri"].startswith("tts://edge_tts/en-US-GuyNeural/")

        stream_res = await client.get(pdata["stream_url"])
        assert stream_res.status_code == 200
        assert stream_res.content == b"ID3fake-mp3-audio-bytes"
