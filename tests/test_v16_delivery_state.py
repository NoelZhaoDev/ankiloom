from __future__ import annotations

from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from ankiloom.anki.client import AnkiConnectClient, AnkiOfflineError, _should_bypass_proxy
from ankiloom.anki.delivery import DeliveryStateService
from ankiloom.api.app import create_app
from ankiloom.config import AnkiConfig, AppConfig, StorageConfig, TTSConfig, load_config


class _SwitchableAnkiClient(AnkiConnectClient):
    """Mock AnkiConnect client that can toggle online/offline and counts version() probes."""

    def __init__(self, config: AnkiConfig, *, online: bool = True) -> None:
        super().__init__(config)
        self.online = online
        self.version_calls = 0
        self.find_notes_calls = 0

    async def version(self) -> int:
        self.version_calls += 1
        if not self.online:
            raise AnkiOfflineError("Anki offline (mock)")
        return 6

    async def find_notes(self, query: str) -> list[int]:
        self.find_notes_calls += 1
        if not self.online:
            raise AnkiOfflineError("Anki offline (mock)")
        return []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("mode", "online", "exp_channel", "exp_can_push", "exp_can_apkg", "exp_probes"),
    [
        ("ankiconnect", True, "ankiconnect", True, False, 1),
        ("ankiconnect", False, "ankiconnect", True, False, 1),
        ("apkg", True, "apkg", False, True, 0),
        ("apkg", False, "apkg", False, True, 0),
        ("hybrid", True, "ankiconnect", True, True, 1),
        ("hybrid", False, "apkg", False, True, 1),
    ],
)
async def test_delivery_state_mode_online_offline_matrix(
    mode: str,
    online: bool,
    exp_channel: str,
    exp_can_push: bool,
    exp_can_apkg: bool,
    exp_probes: int,
) -> None:
    cfg = AppConfig(anki=AnkiConfig(delivery_mode=mode))  # type: ignore[arg-type]
    client = _SwitchableAnkiClient(cfg.anki, online=online)
    svc = DeliveryStateService(cfg, client, ttl_sec=10.0)

    state = await svc.get()
    assert state.configured_mode == mode
    assert state.effective_channel == exp_channel
    assert state.can_push is exp_can_push
    assert state.can_export_apkg is exp_can_apkg
    assert state.anki_online is (online if mode != "apkg" else False)
    assert client.version_calls == exp_probes

    status_dict = state.to_status_dict()
    assert status_dict["delivery_mode"] == mode
    assert status_dict["effective_channel"] == exp_channel
    assert status_dict["can_push"] is exp_can_push
    assert status_dict["can_export_apkg"] is exp_can_apkg
    assert status_dict["online"] is state.anki_online
    assert status_dict["apkg_ready"] is exp_can_apkg


@pytest.mark.asyncio
async def test_delivery_state_ttl_cache_force_and_invalidate() -> None:
    cfg = AppConfig(anki=AnkiConfig(delivery_mode="hybrid"))
    client = _SwitchableAnkiClient(cfg.anki, online=True)
    svc = DeliveryStateService(cfg, client, ttl_sec=30.0)

    st1 = await svc.get()
    assert st1.effective_channel == "ankiconnect"
    assert client.version_calls == 1

    # Flip underlying Anki offline: within TTL, cached result is returned without probing
    client.online = False
    st2 = await svc.get()
    assert st2.effective_channel == "ankiconnect"
    assert client.version_calls == 1

    # force=True bypasses TTL and detects offline -> switches to apkg
    st3 = await svc.get(force=True)
    assert st3.effective_channel == "apkg"
    assert st3.can_push is False
    assert st3.can_export_apkg is True
    assert client.version_calls == 2

    # invalidate() clears cache so next get() re-probes
    client.online = True
    svc.invalidate()
    st4 = await svc.get()
    assert st4.effective_channel == "ankiconnect"
    assert client.version_calls == 3


def test_delivery_mode_source_detection_env_yaml_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 1. Default (not in YAML, not in env)
    monkeypatch.delenv("ANKILOOM_DELIVERY_MODE", raising=False)
    empty_yaml = tmp_path / "empty.yaml"
    empty_yaml.write_text('version: "1.6"\n', encoding="utf-8")
    cfg_default = load_config(empty_yaml)
    assert cfg_default.anki.delivery_mode == "hybrid"
    assert cfg_default.anki.delivery_mode_source == "default"

    # 2. Explicit in YAML
    yaml_cfg = tmp_path / "with_yaml.yaml"
    yaml_cfg.write_text('version: "1.6"\nanki:\n  delivery_mode: "ankiconnect"\n', encoding="utf-8")
    cfg_yaml = load_config(yaml_cfg)
    assert cfg_yaml.anki.delivery_mode == "ankiconnect"
    assert cfg_yaml.anki.delivery_mode_source == "yaml"

    # 3. Overridden by os.environ (env wins over YAML)
    monkeypatch.setenv("ANKILOOM_DELIVERY_MODE", "apkg")
    cfg_env = load_config(yaml_cfg)
    assert cfg_env.anki.delivery_mode == "apkg"
    assert cfg_env.anki.delivery_mode_source == "env"


def test_hybrid_offline_push_503_export_ok_and_intake_local_dedup_no_503(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("ANKILOOM_DELIVERY_MODE", raising=False)
    cfg_path = tmp_path / "config.local.yaml"
    cfg_path.write_text(
        f"""version: "1.6"
storage:
  sqlite_state_db: "{(tmp_path / 'wb.db').as_posix()}"
  sqlite_dict_cache_db: "{(tmp_path / 'cache.db').as_posix()}"
  tts_cache_dir: "{(tmp_path / 'tts').as_posix()}"
  apkg_export_dir: "{(tmp_path / 'exports').as_posix()}"
  anki_schema_cache_dir: "{(tmp_path / 'anki_schema').as_posix()}"
tts:
  enabled: false
anki:
  delivery_mode: "hybrid"
""",
        encoding="utf-8",
    )
    cfg = load_config(cfg_path)
    mock_anki = _SwitchableAnkiClient(cfg.anki, online=False)
    app = create_app(cfg, config_path=cfg_path, anki_client=mock_anki)

    with TestClient(app) as client:
        # /api/anki/status reports hybrid -> apkg channel, mode_source=yaml
        st = client.get("/api/anki/status").json()
        assert st["configured_mode"] == "hybrid"
        assert st["mode_source"] == "yaml"
        assert st["effective_channel"] == "apkg"
        assert st["can_push"] is False
        assert st["can_export_apkg"] is True

        # /api/config exposes delivery_mode_source
        cfg_resp = client.get("/api/config").json()
        assert cfg_resp["anki"]["delivery_mode"] == "hybrid"
        assert cfg_resp["anki"]["delivery_mode_source"] == "yaml"

        # /api/health exposes effective_channel
        health = client.get("/api/health").json()
        assert health["delivery_mode"] == "hybrid"
        assert health["effective_channel"] == "apkg"
        assert health["can_push"] is False
        assert health["can_export_apkg"] is True

        # Hybrid offline intake succeeds with local dedup (NO 503!) and explains local dedup
        r1 = client.post("/api/intake/paste", json={"text": "ephemeral", "lang": "en"})
        assert r1.status_code == 200
        d1 = r1.json()
        assert d1["imported_count"] == 1
        assert "Anki 不可达，已按本地历史去重" in d1["message"]
        assert mock_anki.find_notes_calls == 0

        # Duplicate intake is deduplicated locally without 503
        r2 = client.post("/api/intake/paste", json={"text": "ephemeral", "lang": "en"})
        assert r2.status_code == 200
        assert r2.json()["skipped_duplicate_count"] == 1

        # Hybrid offline: push, pull-flagged, init, snapshot return 503 E-ANKI-OFF with APKG hint
        for endpoint in (
            "/api/anki/push",
            "/api/anki/pull-flagged",
            "/api/anki/init",
            "/api/snapshot/export",
        ):
            resp = client.post(endpoint)
            assert resp.status_code == 503, f"{endpoint} returned {resp.status_code}"
            detail = resp.json()["detail"]
            assert detail["error_code"] == "E-ANKI-OFF"
            assert "APKG" in detail["message"]

        # Meanwhile APKG export works smoothly!
        pid = d1["proposal_ids"][0]
        client.get(f"/api/proposals/{pid}")
        client.patch(f"/api/proposals/{pid}", json={"definition": "短暂的"})
        assert client.post(f"/api/proposals/{pid}/approve").status_code == 200
        exp = client.post("/api/anki/export-apkg")
        assert exp.status_code == 200
        assert exp.json()["card_count"] == 1

        # When Anki comes online and status is refreshed with force=true, channel flips back to ankiconnect
        mock_anki.online = True
        st_online = client.get("/api/anki/status?force=true").json()
        assert st_online["effective_channel"] == "ankiconnect"
        assert st_online["can_push"] is True
        assert st_online["can_export_apkg"] is True


def test_should_bypass_proxy_for_local_and_private_targets() -> None:
    assert _should_bypass_proxy("http://127.0.0.1:8765") is True
    assert _should_bypass_proxy("http://localhost:8765") is True
    assert _should_bypass_proxy("http://[::1]:8765") is True
    assert _should_bypass_proxy("http://host.docker.internal:8765") is True
    assert _should_bypass_proxy("http://192.168.1.20:8765") is True
    assert _should_bypass_proxy("http://my-mac.local:8765") is True
    assert _should_bypass_proxy("https://anki.example.com:8765") is False


@pytest.mark.parametrize(
    ("status_code", "body", "content_type"),
    [
        (502, "<html><body>502 Bad Gateway (proxy)</body></html>", "text/html"),
        (503, "Service Unavailable", "text/plain"),
        (200, "<html>not json</html>", "text/html"),
    ],
)
def test_hybrid_intake_handles_proxy_http_status_and_non_json_without_500(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    status_code: int,
    body: str,
    content_type: str,
) -> None:
    monkeypatch.delenv("ANKILOOM_DELIVERY_MODE", raising=False)
    cfg_path = tmp_path / "config.local.yaml"
    cfg_path.write_text(
        f"""version: "1.6"
storage:
  sqlite_state_db: "{(tmp_path / 'wb.db').as_posix()}"
  sqlite_dict_cache_db: "{(tmp_path / 'cache.db').as_posix()}"
  tts_cache_dir: "{(tmp_path / 'tts').as_posix()}"
  apkg_export_dir: "{(tmp_path / 'exports').as_posix()}"
  anki_schema_cache_dir: "{(tmp_path / 'anki_schema').as_posix()}"
tts:
  enabled: false
anki:
  delivery_mode: "hybrid"
""",
        encoding="utf-8",
    )
    cfg = load_config(cfg_path)

    def _proxy_error_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            status_code,
            text=body,
            headers={"content-type": content_type},
            request=request,
        )

    http_client = httpx.AsyncClient(transport=httpx.MockTransport(_proxy_error_handler))
    anki_client = AnkiConnectClient(cfg.anki, http_client=http_client)
    app = create_app(cfg, config_path=cfg_path, anki_client=anki_client)

    with TestClient(app) as client:
        st = client.get("/api/anki/status").json()
        assert st["effective_channel"] == "apkg"
        assert st["anki_online"] is False

        resp = client.post("/api/intake/paste", json={"text": "serendipity", "lang": "en"})
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["imported_count"] == 1
        assert "Anki 不可达，已按本地历史去重" in data["message"]


def test_hybrid_intake_invalidates_stale_online_cache_on_disconnect(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("ANKILOOM_DELIVERY_MODE", raising=False)
    cfg_path = tmp_path / "config.local.yaml"
    cfg_path.write_text(
        f"""version: "1.6"
storage:
  sqlite_state_db: "{(tmp_path / 'wb.db').as_posix()}"
  sqlite_dict_cache_db: "{(tmp_path / 'cache.db').as_posix()}"
  tts_cache_dir: "{(tmp_path / 'tts').as_posix()}"
  apkg_export_dir: "{(tmp_path / 'exports').as_posix()}"
  anki_schema_cache_dir: "{(tmp_path / 'anki_schema').as_posix()}"
tts:
  enabled: false
anki:
  delivery_mode: "hybrid"
""",
        encoding="utf-8",
    )
    cfg = load_config(cfg_path)
    mock_anki = _SwitchableAnkiClient(cfg.anki, online=True)
    app = create_app(cfg, config_path=cfg_path, anki_client=mock_anki)

    with TestClient(app) as client:
        # Warm cache while Anki is online
        assert client.get("/api/anki/status").json()["effective_channel"] == "ankiconnect"

        # Now Anki closes within the 10s TTL window
        mock_anki.online = False
        resp = client.post("/api/intake/paste", json={"text": "lucid", "lang": "en"})
        assert resp.status_code == 200, resp.text
        assert resp.json()["imported_count"] == 1
        assert "Anki 不可达，已按本地历史去重" in resp.json()["message"]

        # Delivery cache should have been invalidated so /api/anki/status reflects apkg immediately
        st = client.get("/api/anki/status").json()
        assert st["effective_channel"] == "apkg"
        assert st["anki_online"] is False
