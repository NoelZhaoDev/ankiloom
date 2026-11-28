from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from ankiloom.anki.client import AnkiConnectClient, AnkiOfflineError
from ankiloom.api.app import create_app
from ankiloom.config import AnkiConfig, AppConfig, AuthConfig, StorageConfig, TTSConfig


class _OfflineAnkiClient(AnkiConnectClient):
    async def version(self) -> int:
        raise AnkiOfflineError("offline")

    async def find_notes(self, query: str) -> list[int]:
        raise AnkiOfflineError("offline")


def _make_app(tmp_path: Path, *, delivery_mode: str = "apkg", api_token: str = ""):
    tmp_path.mkdir(parents=True, exist_ok=True)
    cfg_path = tmp_path / "config.local.yaml"
    cfg_path.write_text(
        "# User comments must survive structured updates\n"
        "version: '1.5'\n"
        "anki:\n"
        f"  delivery_mode: '{delivery_mode}'\n"
        "auth:\n"
        f"  api_token: '{api_token}'\n",
        encoding="utf-8",
    )
    cfg = AppConfig(
        storage=StorageConfig(
            sqlite_state_db=str(tmp_path / "wb.db"),
            sqlite_dict_cache_db=str(tmp_path / "cache.db"),
            tts_cache_dir=str(tmp_path / "tts"),
            apkg_export_dir=str(tmp_path / "exports"),
        ),
        tts=TTSConfig(enabled=False),
        anki=AnkiConfig(delivery_mode=delivery_mode),  # type: ignore[arg-type]
        auth=AuthConfig(api_token=api_token),
    )
    return create_app(cfg, config_path=cfg_path, anki_client=_OfflineAnkiClient(cfg.anki)), cfg_path


def test_capture_api_json_plain_kana_autodetect_and_dedup(tmp_path: Path) -> None:
    app, _ = _make_app(tmp_path, delivery_mode="ankiconnect", api_token="")
    with TestClient(app) as client:
        # Even in ankiconnect mode with offline Anki, capture defaults allow_offline_fallback=True
        r1 = client.post(
            "/api/intake/capture",
            json={
                "headword": "serendipity",
                "context_hint": "happy accident",
                "notes": "From podcast",
                "source_url": "https://example.com/ep1",
            },
        )
        assert r1.status_code == 200
        d1 = r1.json()
        assert d1["status"] == "queued"
        assert d1["lang"] == "en"
        assert d1["imported_count"] == 1
        assert d1["pending_count"] == 1
        assert d1["proposal_id"]

        prop = client.get(f"/api/proposals/{d1['proposal_id']}").json()
        assert prop["context_hint"] == "happy accident"
        assert prop["raw_row"]["notes"] == "From podcast"
        assert prop["raw_row"]["source_url"] == "https://example.com/ep1"

        # Duplicate capture returns status=duplicate cleanly
        r_dup = client.post("/api/intake/capture", json={"headword": "Serendipity"})
        assert r_dup.status_code == 200
        assert r_dup.json()["status"] == "duplicate"
        assert r_dup.json()["skipped_duplicate_count"] == 1

        # Auto-detect Japanese when Kana is present and lang omitted
        r_ja = client.post("/api/intake/capture", json={"headword": "食べる"})
        assert r_ja.status_code == 200
        assert r_ja.json()["status"] == "queued"
        assert r_ja.json()["lang"] == "ja"
        assert r_ja.json()["pending_count"] == 2

        # Plain text capture with TAB hint
        r_txt = client.post(
            "/api/intake/capture",
            content="ubiquitous\teverywhere",
            headers={"Content-Type": "text/plain; charset=utf-8"},
        )
        assert r_txt.status_code == 200
        assert r_txt.json()["status"] == "queued"
        assert r_txt.json()["headword"] == "ubiquitous"
        prop_txt = client.get(f"/api/proposals/{r_txt.json()['proposal_id']}").json()
        assert prop_txt["context_hint"] == "everywhere"


def test_optional_auth_gate_disabled_vs_enabled_bearer_cookie_and_logout(tmp_path: Path) -> None:
    # 1. Disabled when api_token is empty
    app_open, _ = _make_app(tmp_path / "open", delivery_mode="apkg", api_token="")
    with TestClient(app_open) as client:
        assert client.get("/api/auth/status").json() == {
            "auth_required": False,
            "authenticated": True,
            "media_ticket": None,
        }
        assert client.get("/api/proposals").status_code == 200

    # 2. Enabled when api_token is configured
    secret = "my-cloud-secret-42"
    app_sec, _ = _make_app(tmp_path / "sec", delivery_mode="apkg", api_token=secret)
    with TestClient(app_sec) as client:
        # Health & auth status are publicly reachable
        health = client.get("/api/health")
        assert health.status_code == 200
        assert health.json()["auth_required"] is True

        st = client.get("/api/auth/status").json()
        assert st == {"auth_required": True, "authenticated": False, "media_ticket": None}

        # Protected APIs reject unauthenticated requests with 401 E-AUTH-REQ
        unauth = client.get("/api/proposals")
        assert unauth.status_code == 401
        assert unauth.json()["detail"]["error_code"] == "E-AUTH-REQ"

        # Bearer token works for shortcuts / external capture
        cap_bearer = client.post(
            "/api/intake/capture",
            json={"headword": "lucid"},
            headers={"Authorization": f"Bearer {secret}"},
        )
        assert cap_bearer.status_code == 200
        assert cap_bearer.json()["status"] == "queued"

        # X-API-Key also works
        cap_apikey = client.post(
            "/api/intake/capture",
            json={"headword": "candid"},
            headers={"X-API-Key": secret},
        )
        assert cap_apikey.status_code == 200

        # Wrong login token -> 401
        bad_login = client.post("/api/auth/login", json={"token": "wrong-token"})
        assert bad_login.status_code == 401

        # Correct login -> sets HttpOnly session cookie, subsequent calls pass without header
        ok_login = client.post("/api/auth/login", json={"token": secret})
        assert ok_login.status_code == 200
        assert "ankiloom_session" in ok_login.cookies

        assert client.get("/api/auth/status").json()["authenticated"] is True
        props = client.get("/api/proposals")
        assert props.status_code == 200
        assert len(props.json()["items"]) == 2

        # Config GET must NEVER leak raw api_token
        cfg_resp = client.get("/api/config").json()
        assert cfg_resp["auth"]["enabled"] is True
        assert cfg_resp["auth"]["api_token_configured"] is True
        assert "api_token" not in cfg_resp["auth"]

        # Logout clears cookie -> protected endpoint rejects again
        assert client.post("/api/auth/logout").status_code == 200
        assert client.get("/api/proposals").status_code == 401


def test_structured_config_ignores_readonly_delivery_mode_preserving_comments_and_token(
    tmp_path: Path,
) -> None:
    secret = "keep-this-token"
    app, cfg_path = _make_app(tmp_path, delivery_mode="ankiconnect", api_token=secret)
    with TestClient(app) as client:
        upd = client.put(
            "/api/config",
            json={"anki": {"delivery_mode": "apkg", "apkg_history_limit": 12}},
            headers={"Authorization": f"Bearer {secret}"},
        )
        assert upd.status_code == 200
        body = upd.json()
        # V1.6: delivery_mode is read-only via PUT /api/config and emits a warning
        assert body["anki"]["delivery_mode"] == "ankiconnect"
        assert body["anki"]["apkg_history_limit"] == 12
        assert body["auth"]["enabled"] is True
        assert body.get("warnings") and any("delivery_mode" in w for w in body["warnings"])

        # Verify comments, original delivery_mode, and api_token were preserved in YAML on disk
        raw_disk = cfg_path.read_text(encoding="utf-8")
        assert "# User comments must survive structured updates" in raw_disk
        assert "delivery_mode: 'ankiconnect'" in raw_disk or "delivery_mode: ankiconnect" in raw_disk
        assert "apkg_history_limit: 12" in raw_disk
        assert secret in raw_disk

        # Live runtime remains ankiconnect
        st = client.get("/api/anki/status", headers={"Authorization": f"Bearer {secret}"}).json()
        assert st["delivery_mode"] == "ankiconnect"
        assert st["apkg_ready"] is False
