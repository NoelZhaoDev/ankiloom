from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from ankiloom.api.app import create_app
from ankiloom.config import AppConfig, StorageConfig

REPO_ROOT = Path(__file__).resolve().parents[1]
FRONTEND_DIR = REPO_ROOT / "frontend"
FRONTEND_DIST = FRONTEND_DIR / "dist"


def test_minimalist_frontend_has_no_router_and_built_dist_exists() -> None:
    """AGENTS.md §1 & Spec §9.6: Single-view frontend with zero routing libraries and valid static build."""
    pkg = json.loads((FRONTEND_DIR / "package.json").read_text(encoding="utf-8"))
    all_deps = {**pkg.get("dependencies", {}), **pkg.get("devDependencies", {})}
    forbidden_routers = ("react-router", "react-router-dom", "wouter", "@tanstack/react-router")
    for router_pkg in forbidden_routers:
        assert router_pkg not in all_deps, f"Forbidden router dependency found: {router_pkg}"

    # Verify zero router imports in frontend/src
    for ts_file in (FRONTEND_DIR / "src").rglob("*.ts*"):
        text = ts_file.read_text(encoding="utf-8")
        assert "react-router" not in text
        assert "BrowserRouter" not in text
        assert "HashRouter" not in text

    # Verify production static build artifacts exist
    index_html = FRONTEND_DIST / "index.html"
    assets_dir = FRONTEND_DIST / "assets"
    assert index_html.is_file(), "frontend/dist/index.html missing (run npm run build)"
    assert assets_dir.is_dir() and any(assets_dir.iterdir()), "frontend/dist/assets missing"


def test_hotkeys_module_covers_full_keyboard_contract() -> None:
    hotkeys_src = (FRONTEND_DIR / "src" / "hooks" / "useHotkeys.ts").read_text(encoding="utf-8")
    for required_token in (
        "isEditableTarget",
        "metaKey",
        "ctrlKey",
        "e.key >= '1' && e.key <= '5'",
        "onReplayPrimary",
        "onReplayWord",
        "onToggleRawHtml",
        "onGenerateExamples",
        "onApprove",
        "onSkip",
    ):
        assert required_token in hotkeys_src


@pytest.mark.asyncio
async def test_fastapi_serves_static_frontend_and_api_single_port(tmp_path: Path) -> None:
    cfg = AppConfig(
        storage=StorageConfig(
            sqlite_state_db=str(tmp_path / "wb.db"),
            sqlite_dict_cache_db=str(tmp_path / "cache.db"),
            tts_cache_dir=str(tmp_path / "tts"),
            local_media_dir=str(tmp_path / "media"),
        )
    )
    app = create_app(cfg, frontend_dist_dir=FRONTEND_DIST)
    await app.state.container.workbench_repo.init_db()
    await app.state.container.cache_repo.init_db()

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        root_res = await client.get("/")
        assert root_res.status_code == 200
        assert "text/html" in root_res.headers["content-type"]
        assert "AnkiLoom" in root_res.text

        health_res = await client.get("/api/health")
        assert health_res.status_code == 200
        assert health_res.json()["status"] == "ok"

        anki_res = await client.get("/api/anki/status")
        assert anki_res.status_code == 200
        assert "online" in anki_res.json()


def test_intake_modal_tab_support_and_client_non_json_guard() -> None:
    modal_src = (FRONTEND_DIR / "src" / "components" / "IntakeModal.tsx").read_text(
        encoding="utf-8"
    )
    assert "e.key === 'Tab'" in modal_src
    assert "insertAtSelection('\\t')" in modal_src
    assert "extractTsvFromHtmlTable" in modal_src
    assert "E-ANKI-OFF" in modal_src
    assert "知晓风险，仍要离线导入" in modal_src

    client_src = (FRONTEND_DIR / "src" / "api" / "client.ts").read_text(encoding="utf-8")
    assert "try {\n      payload = JSON.parse(text)" in client_src
    assert "服务端返回了非 JSON 响应" in client_src


def test_v11_settings_drawer_hotkey_suspension_and_multisource_badges() -> None:
    """Spec V1.1 §5.5: Settings drawer dual-tab, Esc close, hotkey suspension, source badges & on_demand bar."""
    app_src = (FRONTEND_DIR / "src" / "App.tsx").read_text(encoding="utf-8")
    assert "settingsDrawerOpen" in app_src
    assert "disabled: intakeOpen || settingsDrawerOpen" in app_src
    assert "if (settingsDrawerOpen)" in app_src

    topbar_src = (FRONTEND_DIR / "src" / "components" / "TopBar.tsx").read_text(encoding="utf-8")
    assert "onOpenSettings" in topbar_src

    drawer_src = (FRONTEND_DIR / "src" / "components" / "SettingsDrawer.tsx").read_text(
        encoding="utf-8"
    )
    for token in (
        "快捷配置与自检",
        "高级 YAML",
        "测试所有连接",
        "保存并热重载",
        "校验并保存",
        "draggable",
        "runHealthCheck",
        "updateRawConfig",
    ):
        assert token in drawer_src

    stage_src = (FRONTEND_DIR / "src" / "components" / "ReviewStage.tsx").read_text(
        encoding="utf-8"
    )
    assert "source_label" in stage_src
    assert "available_on_demand_dicts" in stage_src
    assert "onEnrichOnDemand" in stage_src


def test_p0_fixes_preview_hot_reload_tts_select_and_idempotent_raw_html_open() -> None:
    """Regression checks for TODO P0 #1, #2, #3."""
    # #1: ReferencePane runs preview-fields for ALL templates (including builtin) with previewTemplate & configRevision deps
    ref_src = (FRONTEND_DIR / "src" / "components" / "ReferencePane.tsx").read_text(
        encoding="utf-8"
    )
    assert "!isCustomTemplate" not in ref_src
    assert "previewProposalFields" in ref_src
    assert "previewTemplate," in ref_src
    assert "configRevision," in ref_src
    assert "ipaDraft," in ref_src

    # #2: SettingsDrawer uses <select> + custom voice option (no <datalist>) with expanded Edge-TTS presets
    drawer_src = (FRONTEND_DIR / "src" / "components" / "SettingsDrawer.tsx").read_text(
        encoding="utf-8"
    )
    assert "<datalist" not in drawer_src
    assert "CUSTOM_VOICE_OPTION" in drawer_src
    assert "自定义音色..." in drawer_src
    assert "getVoicePresetItemsForLang" in drawer_src

    tts_src = (FRONTEND_DIR / "src" / "utils" / "ttsPreview.ts").read_text(encoding="utf-8")
    for preset_voice in (
        "en-GB-SoniaNeural",
        "en-GB-LibbyNeural",
        "en-GB-RyanNeural",
        "en-GB-ThomasNeural",
        "en-US-JennyNeural",
        "en-US-AvaNeural",
        "en-US-AndrewNeural",
        "en-AU-NatashaNeural",
        "ja-JP-NanamiNeural",
        "ja-JP-KeitaNeural",
    ):
        assert preset_voice in tts_src

    # #3: DefinitionBuilder "打开原词典" uses idempotent onEnsureRawHtmlOpen (never closes right pane)
    app_src = (FRONTEND_DIR / "src" / "App.tsx").read_text(encoding="utf-8")
    assert "handleEnsureRawHtmlOpen" in app_src
    assert "onEnsureRawHtmlOpen={handleEnsureRawHtmlOpen}" in app_src

    stage_src = (FRONTEND_DIR / "src" / "components" / "ReviewStage.tsx").read_text(
        encoding="utf-8"
    )
    assert "onOpenRawHtml={onEnsureRawHtmlOpen}" in stage_src


def test_v15_declutter_apkg_auth_gate_and_pwa_manifest() -> None:
    """V1.5 checks: PWA manifest, h-dvh mobile layout, APKG/Auth UI, and no duplicate module toggle bars."""
    assert (FRONTEND_DIST / "manifest.webmanifest").is_file()
    assert (FRONTEND_DIST / "icon.svg").is_file()

    app_src = (FRONTEND_DIR / "src" / "App.tsx").read_text(encoding="utf-8")
    assert "h-dvh" in app_src
    assert "ApkgHistoryModal" in app_src
    assert "AuthGateOverlay" in app_src
    assert "handleExportApkg" in app_src

    topbar_src = (FRONTEND_DIR / "src" / "components" / "TopBar.tsx").read_text(encoding="utf-8")
    assert "导出 APKG" in topbar_src
    assert "APKG 导出历史" in topbar_src
    assert "MoreHorizontal" in topbar_src

    stage_src = (FRONTEND_DIR / "src" / "components" / "ReviewStage.tsx").read_text(
        encoding="utf-8"
    )
    assert "renderModuleQuickToggles" not in stage_src
    assert "lg:hidden shrink-0 border-t" in stage_src

    drawer_src = (FRONTEND_DIR / "src" / "components" / "SettingsDrawer.tsx").read_text(
        encoding="utf-8"
    )
    assert "delivery_mode" in drawer_src
    assert "/api/intake/capture" in drawer_src


def test_v16_adaptive_delivery_channel_and_readonly_settings_card() -> None:
    """V1.6 M2 checks: useDeliveryChannel hook, Hybrid channel badge, read-only delivery status card."""
    hook_path = FRONTEND_DIR / "src" / "hooks" / "useDeliveryChannel.ts"
    assert hook_path.is_file()
    hook_src = hook_path.read_text(encoding="utf-8")
    for token in ("HYBRID_POLL_INTERVAL_MS", "visibilitychange", "focus", "effective_channel"):
        assert token in hook_src

    app_src = (FRONTEND_DIR / "src" / "App.tsx").read_text(encoding="utf-8")
    assert "useDeliveryChannel" in app_src
    assert "deliveryChannel={delivery.channel}" in app_src

    topbar_src = (FRONTEND_DIR / "src" / "components" / "TopBar.tsx").read_text(encoding="utf-8")
    assert "Hybrid · 直推" in topbar_src
    assert "Hybrid · APKG" in topbar_src
    assert "canExportApkg && deliveryChannel === 'ankiconnect'" in topbar_src
    assert "{canPush && (" in topbar_src

    drawer_src = (FRONTEND_DIR / "src" / "components" / "SettingsDrawer.tsx").read_text(
        encoding="utf-8"
    )
    assert 'aria-label="Anki 输出模式"' not in drawer_src
    assert "dirtyDeliveryMode" not in drawer_src
    assert "立即重新检测" in drawer_src
    assert "ANKILOOM_DELIVERY_MODE" in drawer_src
    assert "delivery_mode_source" in drawer_src
