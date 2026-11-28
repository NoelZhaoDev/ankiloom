from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from ankiloom.api.app import create_app
from ankiloom.config import (
    AppConfig,
    DictionariesConfig,
    DictionarySourceConfig,
    LanguageDictionariesConfig,
    LLMConfig,
    LLMProviderConfig,
    StorageConfig,
)
from ankiloom.dict_engine.raw_index import build_raw_sqlite
from ankiloom.llm.client import LLMClient
from ankiloom.media.resolver import MediaResolver
from ankiloom.media.tts import TTSService
from tests.conftest import FAKE_MP3_WORD

FAKE_TTS_BYTES = b"ID3\x03\x00\x00\x00\x00\x00\x00\xff\xfb\x90\x22" + b"\x55" * 40


async def _fake_tts(text: str, voice: str, out_path: Path) -> None:
    out_path.write_bytes(FAKE_TTS_BYTES)


@pytest.mark.asyncio
async def test_api_intake_enrich_select_approve_generate_and_media_stream(
    tmp_path: Path,
    synthetic_mdict_files: tuple[Path, Path],
    synthetic_xlsx_file: Path,
) -> None:
    mdx_path, _ = synthetic_mdict_files
    dict_sqlite = tmp_path / "mini.sqlite"
    build_raw_sqlite(mdx_path, dict_sqlite)

    cfg = AppConfig(
        storage=StorageConfig(
            sqlite_state_db=str(tmp_path / "workbench.db"),
            sqlite_dict_cache_db=str(tmp_path / "dict_cache.db"),
            tts_cache_dir=str(tmp_path / "tts_cache"),
            local_media_dir=str(tmp_path / "media"),
        ),
        llm=LLMConfig(
            default_provider="mock",
            providers={
                "mock": LLMProviderConfig(
                    base_url="http://mock.local/v1", api_key="k", model="m"
                )
            },
            task_routing={"example_generation": "mock"},
        ),
        dictionaries=DictionariesConfig(
            {
                "en": LanguageDictionariesConfig(
                    sources=[
                        DictionarySourceConfig(
                            id="mini",
                            label="Mini Dict",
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
    )

    def llm_handler(request: httpx.Request) -> httpx.Response:
        payload = json.dumps(
            {
                "examples": [
                    {"text": "AI sentence 1 for record.", "translation": "AI 例句 1。"},
                    {"text": "AI sentence 2 for record.", "translation": "AI 例句 2。"},
                    {"text": "AI sentence 3 for record.", "translation": "AI 例句 3。"},
                ]
            },
            ensure_ascii=False,
        )
        return httpx.Response(200, json={"choices": [{"message": {"content": payload}}]})

    mock_llm = LLMClient(
        cfg.llm, http_client=httpx.AsyncClient(transport=httpx.MockTransport(llm_handler))
    )
    tts_svc = TTSService(cfg.tts, cfg.storage.tts_cache_dir, synthesizer=_fake_tts)
    media_resolver = MediaResolver(cfg, tts_svc, ffmpeg_detector=lambda: None)

    from ankiloom.anki.client import AnkiConnectClient

    def empty_online_anki(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"result": [], "error": None})

    mock_anki = AnkiConnectClient(
        cfg.anki, http_client=httpx.AsyncClient(transport=httpx.MockTransport(empty_online_anki))
    )

    app = create_app(
        cfg,
        llm_client=mock_llm,
        tts_service=tts_svc,
        media_resolver=media_resolver,
        anki_client=mock_anki,
    )
    await app.state.container.workbench_repo.init_db()
    await app.state.container.cache_repo.init_db()

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        # 1. Health endpoint reports ffmpeg status
        health = await client.get("/api/health")
        assert health.status_code == 200
        assert health.json()["ffmpeg_available"] is False

        # 2. File intake (.xlsx upload)
        files = {
            "file": (
                "inbox.xlsx",
                synthetic_xlsx_file.read_bytes(),
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
        }
        up_res = await client.post("/api/intake/file", files=files)
        assert up_res.status_code == 200
        assert up_res.json()["imported_count"] == 3

        # 3. Quick paste with duplicate triggers E-INTAKE-DUP
        paste_res = await client.post(
            "/api/intake/paste", json={"text": "record\nserendipity\thappy discovery"}
        )
        assert paste_res.status_code == 200
        assert paste_res.json()["imported_count"] == 1
        assert paste_res.json()["skipped_duplicate_count"] == 1
        assert paste_res.json()["error_code"] == "E-INTAKE-DUP"

        # 4. Fetch proposals & fast-path enrich "record"
        list_res = await client.get("/api/proposals")
        items = list_res.json()["items"]
        record_item = next(i for i in items if i["selected_fields"]["headword"] == "record")
        pid = record_item["proposal_id"]

        fast_res = await client.get(f"/api/proposals/{pid}")
        assert fast_res.status_code == 200
        data = fast_res.json()
        assert data["status"] == "ENRICHED"
        assert data["selected_fields"]["ipa"] == "/ˈrek.ɔːd/"
        assert data["selected_fields"]["word_audio_uri"] == "mdd://mini/record_us.mp3"
        assert len(data["candidates"]["examples"]) == 2

        # 5. Raw HTML escape hatch
        raw_res = await client.get(f"/api/proposals/{pid}/raw-html")
        assert raw_res.status_code == 200
        assert "/ˈrek.ɔːd/" in raw_res.json()["entries"][0]["html"]

        # 6. Select example #2 (no native audio) -> auto-synthesizes TTS URI
        patch_res = await client.patch(f"/api/proposals/{pid}", json={"example_id": "ex_2"})
        assert patch_res.status_code == 200
        selected_uri = patch_res.json()["selected_fields"]["example_audio_uri"]
        assert selected_uri is not None and selected_uri.startswith("tts://edge_tts/")

        # 7. Generate 3 AI examples (G hotkey)
        gen_res = await client.post(f"/api/proposals/{pid}/generate-examples")
        assert gen_res.status_code == 200
        assert len(gen_res.json()["candidates"]["examples"]) == 5

        # 8. Approve proposal -> APPROVED
        app_res = await client.post(f"/api/proposals/{pid}/approve")
        assert app_res.status_code == 200
        assert app_res.json()["status"] == "APPROVED"

        # 9. Media stream: real MDD BLOB + missing MDD fallback to TTS
        mdd_stream = await client.get(
            "/api/media/stream", params={"uri": "mdd://mini/record_us.mp3"}
        )
        assert mdd_stream.status_code == 200
        assert mdd_stream.content == FAKE_MP3_WORD
        assert mdd_stream.headers["x-ankiloom-anki-filename"].startswith("ankiloom_mdd_")

        fb_stream = await client.get(
            "/api/media/stream",
            params={
                "uri": "mdd://mini/missing_audio.mp3",
                "fallback_text": "Keep a record",
                "lang": "en",
            },
        )
        assert fb_stream.status_code == 200
        assert fb_stream.content == FAKE_TTS_BYTES
        assert fb_stream.headers["x-ankiloom-fallback"] == "tts"
        assert fb_stream.headers["x-ankiloom-error-code"] == "E-MDD-MISS"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("scenario", "expected_status", "expected_code", "expected_msg_substr"),
    [
        ("http_401", 502, "E-LLM-REQ", "Invalid API Key"),
        ("connect_err", 503, "E-LLM-REQ", "Failed to reach LLM provider"),
        ("timeout", 504, "E-LLM-REQ", "timed out"),
        ("bad_json", 422, "E-LLM-FMT", "E-LLM-FMT"),
    ],
)
async def test_generate_examples_returns_structured_json_errors_instead_of_500(
    tmp_path: Path,
    scenario: str,
    expected_status: int,
    expected_code: str,
    expected_msg_substr: str,
) -> None:
    cfg = AppConfig(
        storage=StorageConfig(
            sqlite_state_db=str(tmp_path / f"wb_{scenario}.db"),
            sqlite_dict_cache_db=str(tmp_path / f"cache_{scenario}.db"),
            tts_cache_dir=str(tmp_path / "tts"),
            local_media_dir=str(tmp_path / "media"),
        ),
        llm=LLMConfig(
            default_provider="mock",
            providers={
                "mock": LLMProviderConfig(
                    base_url="http://mock.local/v1",
                    api_key="k",
                    model="qwen3",
                    max_retries=0,
                )
            },
            task_routing={"example_generation": "mock"},
        ),
    )

    def llm_handler(_request: httpx.Request) -> httpx.Response:
        if scenario == "http_401":
            return httpx.Response(401, json={"error": {"message": "Invalid API Key"}})
        if scenario == "connect_err":
            raise httpx.ConnectError("Connection refused")
        if scenario == "timeout":
            raise httpx.ReadTimeout("Read timed out")
        return httpx.Response(200, json={"choices": [{"message": {"content": "not json"}}]})

    from ankiloom.anki.client import AnkiConnectClient

    def empty_online_anki(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"result": [], "error": None})

    app = create_app(
        cfg,
        llm_client=LLMClient(
            cfg.llm, http_client=httpx.AsyncClient(transport=httpx.MockTransport(llm_handler))
        ),
        tts_service=TTSService(cfg.tts, cfg.storage.tts_cache_dir, synthesizer=_fake_tts),
        anki_client=AnkiConnectClient(
            cfg.anki, http_client=httpx.AsyncClient(transport=httpx.MockTransport(empty_online_anki))
        ),
    )
    await app.state.container.workbench_repo.init_db()
    await app.state.container.cache_repo.init_db()

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        paste = await client.post("/api/intake/paste", json={"text": "record"})
        pid = paste.json()["proposal_ids"][0]

        res = await client.post(f"/api/proposals/{pid}/generate-examples")
        assert res.status_code == expected_status
        assert "application/json" in res.headers["content-type"]
        detail = res.json()["detail"]
        assert detail["error_code"] == expected_code
        assert expected_msg_substr in detail["message"]


@pytest.mark.asyncio
async def test_api_intake_offline_anki_requires_explicit_confirmation(
    tmp_path: Path, synthetic_xlsx_file: Path
) -> None:
    from ankiloom.anki.client import AnkiConnectClient
    from ankiloom.config import AnkiConfig

    cfg = AppConfig(
        storage=StorageConfig(
            sqlite_state_db=str(tmp_path / "wb_offline.db"),
            sqlite_dict_cache_db=str(tmp_path / "cache_offline.db"),
            tts_cache_dir=str(tmp_path / "tts"),
            local_media_dir=str(tmp_path / "media"),
        ),
        anki=AnkiConfig(delivery_mode="ankiconnect"),
    )

    def offline_anki(_req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("mock offline anki")

    app = create_app(
        cfg,
        tts_service=TTSService(cfg.tts, cfg.storage.tts_cache_dir, synthesizer=_fake_tts),
        anki_client=AnkiConnectClient(
            cfg.anki, http_client=httpx.AsyncClient(transport=httpx.MockTransport(offline_anki))
        ),
    )
    await app.state.container.workbench_repo.init_db()
    await app.state.container.cache_repo.init_db()
    await app.state.container.workbench_repo.record_synced_headword("en", "record", anki_note_id=1)

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        # Default paste/file reject when Anki is offline (503 E-ANKI-OFF)
        paste_blocked = await client.post("/api/intake/paste", json={"text": "record\napple"})
        assert paste_blocked.status_code == 503
        assert paste_blocked.json()["detail"]["error_code"] == "E-ANKI-OFF"

        files = {
            "file": (
                "inbox.xlsx",
                synthetic_xlsx_file.read_bytes(),
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
        }
        file_blocked = await client.post("/api/intake/file", files=files)
        assert file_blocked.status_code == 503
        assert file_blocked.json()["detail"]["error_code"] == "E-ANKI-OFF"

        # Explicit allow_offline_fallback=true succeeds & enforces preserved local history
        paste_ok = await client.post(
            "/api/intake/paste",
            json={"text": "record\napple", "allow_offline_fallback": True},
        )
        assert paste_ok.status_code == 200
        body = paste_ok.json()
        assert body["imported_count"] == 1
        assert body["skipped_duplicate_count"] == 1
        assert body["skipped_duplicates"] == ["record"]
        assert "Anki 离线" in body["message"]

        file_ok = await client.post(
            "/api/intake/file",
            files=files,
            data={"allow_offline_fallback": "true"},
        )
        assert file_ok.status_code == 200
        assert file_ok.json()["imported_count"] == 1  # only "食べる" remains new
