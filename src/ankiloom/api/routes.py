from __future__ import annotations

import asyncio
import json
import mimetypes
import re
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import urlencode

from fastapi import APIRouter, Body, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import (
    FileResponse,
    JSONResponse,
    PlainTextResponse,
    Response,
    StreamingResponse,
)
from jinja2 import TemplateError
from pydantic import BaseModel, Field

from ankiloom.anki.apkg_exporter import (
    _build_field_aware_fallback_templates,
    load_exported_anki_schema,
)
from ankiloom.anki.client import AnkiOfflineError, AnkiRpcError
from ankiloom.anki.provisioner import (
    ANKILOOM_BASIC_CSS,
    ANKILOOM_BASIC_MODEL,
    ANKILOOM_BASIC_TEMPLATES,
)
from ankiloom.anki.sync_service import PushSummary
from ankiloom.api.auth import (
    SESSION_COOKIE_NAME,
    build_scoped_ticket,
    build_session_cookie_value,
    is_https_request,
    is_request_authenticated,
    verify_api_token,
)
from ankiloom.config_manager import ConfigValidationError
from ankiloom.db.connection import open_sqlite_sync
from ankiloom.dict_engine.raw_index import RawDictStore
from ankiloom.intake.importer import parse_quick_paste
from ankiloom.llm.client import LLMFormatError, LLMRequestError
from ankiloom.media.resolver import MediaNotFoundError
from ankiloom.models import (
    ApkgExportBatch,
    ApkgExportSummary,
    CardProposal,
    ErrorCode,
    IntakeItem,
    IntakeSummary,
    OnDemandEnrichResult,
    ProposalMode,
    ProposalStatus,
    SelectedFields,
    utc_now_iso,
)
from ankiloom.scheduler.queue import PrefetchPriority
from ankiloom.snapshot.exporter import SnapshotResult

router = APIRouter(prefix="/api")

HEALTH_CHECK_ITEM_TIMEOUT_SEC = 3.0


class PasteIntakeRequest(BaseModel):
    text: str = Field(min_length=1)
    lang: str | None = None
    allow_offline_fallback: bool = False


class AuthLoginRequest(BaseModel):
    token: str = Field(min_length=1)


class CaptureResponse(BaseModel):
    status: str  # queued | duplicate | empty
    headword: str = ""
    lang: str = "en"
    proposal_id: str | None = None
    proposal_ids: list[str] = Field(default_factory=list)
    imported_count: int = 0
    skipped_duplicate_count: int = 0
    pending_count: int = 0
    message: str = ""


_KANA_RE = re.compile(r"[\u3040-\u30ff]")


def _detect_capture_lang(headword: str, explicit_lang: str | None, container: Any) -> str:
    if explicit_lang and explicit_lang.strip():
        return explicit_lang.strip().lower()
    if _KANA_RE.search(headword):
        has_ja = "ja" in container.config.dictionaries or "ja" in container.config.anki.mappings
        if has_ja:
            return "ja"
    return container.config.runtime.default_lang.strip().lower() or "en"


class ProposalUpdateRequest(BaseModel):
    ipa: str | None = None
    word_audio_uri: str | None = None
    pos: str | None = None
    definition: str | None = None
    example_id: str | None = None
    example_text: str | None = None
    example_translation: str | None = None
    example_audio_uri: str | None = None
    update_candidate_id: str | None = None
    extra: dict[str, Any] | None = None


class OnDemandEnrichRequest(BaseModel):
    fields: list[str] | None = None


class TTSPreviewRequest(BaseModel):
    text: str = Field(min_length=1)
    lang: str = "en"
    voice: str | None = None


class PreviewFieldsRequest(BaseModel):
    pos: str | None = None
    definition: str | None = None
    ipa: str | None = None
    word_audio_uri: str | None = None
    example_text: str | None = None
    example_translation: str | None = None
    example_audio_uri: str | None = None
    extra: dict[str, Any] | None = None


class SnapshotExportRequest(BaseModel):
    export_dir: str | None = None
    decks: list[str] | None = None


class ProposalListResponse(BaseModel):
    items: list[CardProposal]
    counts: dict[str, int]


class ResolveConflictRequest(BaseModel):
    proposal_id: str
    action: str
    existing_note_id: int | None = None


class CloneProposalRequest(BaseModel):
    context_hint: str | None = None
    reset_selection: bool = True


class StructuredConfigUpdateRequest(BaseModel):
    dictionaries: dict[str, Any] | None = None
    llm: dict[str, Any] | None = None
    tts: dict[str, Any] | None = None
    runtime: dict[str, Any] | None = None
    anki: dict[str, Any] | None = None


def _get_container(request: Request):
    return request.app.state.container


def _probe_dict_sqlite_sync(sqlite_path: str) -> tuple[str, str]:
    path = Path(sqlite_path)
    if not path.is_file():
        return "error", f"索引文件不存在：{sqlite_path}"
    try:
        with open_sqlite_sync(path, read_only=True) as conn:
            conn.execute("SELECT 1 FROM entries LIMIT 1").fetchone()
            meta_row = conn.execute(
                "SELECT value FROM meta WHERE key = 'entry_count'"
            ).fetchone()
            if meta_row and meta_row[0]:
                return "ok", f"可读 · {meta_row[0]} 词条 ({sqlite_path})"
            return "ok", f"可读 ({sqlite_path})"
    except sqlite3.Error as exc:
        return "error", f"SQLite 读取失败：{exc}"
    except Exception as exc:
        return "error", f"检测失败：{exc}"


@router.get("/health")
async def health(request: Request) -> dict[str, Any]:
    container = _get_container(request)
    return {
        "status": "ok",
        "default_lang": container.config.runtime.default_lang,
        "delivery_mode": container.config.anki.delivery_mode,
        "auth_required": container.config.auth.enabled,
        "ffmpeg_available": container.media_resolver.is_ffmpeg_available(),
        "tts_enabled": container.config.tts.enabled,
    }


@router.post("/health/check")
async def health_check(request: Request) -> dict[str, Any]:
    """One-click concurrent connectivity check (max 3s per probe)."""
    container = _get_container(request)
    started = time.perf_counter()

    async def _check_anki() -> dict[str, Any]:
        t0 = time.perf_counter()
        if container.config.anki.delivery_mode == "apkg":
            return {
                "name": "Anki 输出 (APKG)",
                "status": "ok",
                "latency_ms": 0,
                "detail": f"APKG 离线导出模式（已禁用 AnkiConnect · 输出目录 {container.config.storage.apkg_export_dir}）",
            }
        try:
            ver = await asyncio.wait_for(
                container.anki_client.version(), timeout=HEALTH_CHECK_ITEM_TIMEOUT_SEC
            )
            return {
                "name": "AnkiConnect",
                "status": "ok",
                "latency_ms": int((time.perf_counter() - t0) * 1000),
                "detail": f"v{ver} · {container.config.anki.connect_url}",
            }
        except TimeoutError:
            return {
                "name": "AnkiConnect",
                "status": "error",
                "latency_ms": int((time.perf_counter() - t0) * 1000),
                "detail": f"连接超时 (>3s) · {container.config.anki.connect_url}",
            }
        except (AnkiOfflineError, AnkiRpcError) as exc:
            return {
                "name": "AnkiConnect",
                "status": "error",
                "latency_ms": int((time.perf_counter() - t0) * 1000),
                "detail": str(exc),
            }

    async def _check_tts() -> dict[str, Any]:
        t0 = time.perf_counter()
        tts_cfg = container.config.tts
        ffmpeg_ok = container.media_resolver.is_ffmpeg_available()
        ffmpeg_note = "ffmpeg 可用" if ffmpeg_ok else "ffmpeg 未安装（.spx 将降级 TTS）"
        if not tts_cfg.enabled:
            return {
                "name": f"TTS ({tts_cfg.default_engine})",
                "status": "warn",
                "latency_ms": int((time.perf_counter() - t0) * 1000),
                "detail": f"TTS 已关闭 · {ffmpeg_note}",
            }
        try:
            cache_dir = Path(container.config.storage.tts_cache_dir)
            cache_dir.mkdir(parents=True, exist_ok=True)
            return {
                "name": f"TTS ({tts_cfg.default_engine})",
                "status": "ok",
                "latency_ms": int((time.perf_counter() - t0) * 1000),
                "detail": f"已启用 · 缓存目录可写 · {ffmpeg_note}",
            }
        except Exception as exc:
            return {
                "name": f"TTS ({tts_cfg.default_engine})",
                "status": "error",
                "latency_ms": int((time.perf_counter() - t0) * 1000),
                "detail": f"TTS 缓存目录异常：{exc}",
            }

    async def _check_llm(name: str) -> dict[str, Any]:
        try:
            return await asyncio.wait_for(
                container.llm_client.probe_provider(
                    name, timeout_sec=HEALTH_CHECK_ITEM_TIMEOUT_SEC
                ),
                timeout=HEALTH_CHECK_ITEM_TIMEOUT_SEC + 0.2,
            )
        except TimeoutError:
            prov = container.config.llm.providers.get(name)
            label = f"{name} ({prov.model})" if prov else name
            return {
                "id": name,
                "name": label,
                "status": "error",
                "latency_ms": int(HEALTH_CHECK_ITEM_TIMEOUT_SEC * 1000),
                "detail": "连接超时 (>3s)",
            }

    async def _check_dict(lang: str, src: Any) -> dict[str, Any]:
        t0 = time.perf_counter()
        try:
            status, detail = await asyncio.wait_for(
                asyncio.to_thread(_probe_dict_sqlite_sync, src.raw_sqlite_path),
                timeout=HEALTH_CHECK_ITEM_TIMEOUT_SEC,
            )
        except TimeoutError:
            status, detail = "error", f"读取超时 (>3s)：{src.raw_sqlite_path}"
        return {
            "id": src.id,
            "lang": lang,
            "name": src.label,
            "tier": src.tier,
            "trigger_mode": src.trigger_mode,
            "status": status,
            "latency_ms": int((time.perf_counter() - t0) * 1000),
            "detail": detail,
        }

    provider_names = list(container.config.llm.providers.keys())
    enabled_dicts = container.config.dictionaries.all_enabled_sources_with_lang()

    anki_task = _check_anki()
    tts_task = _check_tts()
    llm_tasks = [_check_llm(name) for name in provider_names]
    dict_tasks = [_check_dict(lang, src) for lang, src in enabled_dicts]

    results = await asyncio.gather(anki_task, tts_task, *llm_tasks, *dict_tasks)
    anki_res = results[0]
    tts_res = results[1]
    llm_results = list(results[2 : 2 + len(llm_tasks)])
    dict_results = list(results[2 + len(llm_tasks) :])

    all_statuses = [
        anki_res["status"],
        tts_res["status"],
        *(item["status"] for item in llm_results),
        *(item["status"] for item in dict_results),
    ]
    if all(s == "ok" for s in all_statuses):
        overall = "ok"
    elif all(s == "error" for s in all_statuses):
        overall = "error"
    else:
        overall = "degraded"

    return {
        "status": overall,
        "checked_at": utc_now_iso(),
        "total_latency_ms": int((time.perf_counter() - started) * 1000),
        "anki": anki_res,
        "tts": tts_res,
        "llm_providers": llm_results,
        "dictionaries": dict_results,
    }


# ---------------------------------------------------------------------------
# Configuration Read / Write / Hot-Reload Endpoints (V1.1)
# ---------------------------------------------------------------------------


@router.get("/config")
async def get_config(request: Request) -> dict[str, Any]:
    """Return sanitized structured config JSON for Settings Drawer Tab 1."""
    container = _get_container(request)
    return container.config_manager.get_sanitized_config(container.config)


@router.put("/config")
async def update_config(
    body: StructuredConfigUpdateRequest, request: Request
) -> dict[str, Any]:
    """Comment-preserving structured config update + atomic save + hot reload."""
    container = _get_container(request)
    payload = body.model_dump(exclude_none=True)
    try:
        new_cfg = await container.config_manager.save_structured_update(
            payload, current_config=container.config
        )
    except ConfigValidationError as exc:
        raise HTTPException(status_code=422, detail=exc.to_detail()) from exc

    container.reload_config(new_cfg)
    return container.config_manager.get_sanitized_config(container.config)


@router.get("/config/raw", response_class=PlainTextResponse)
async def get_config_raw(request: Request) -> PlainTextResponse:
    """Return raw YAML text of config.local.yaml for Settings Drawer Tab 2."""
    container = _get_container(request)
    raw_text = container.config_manager.get_raw_yaml(container.config)
    return PlainTextResponse(content=raw_text, media_type="text/plain; charset=utf-8")


@router.put("/config/raw")
async def update_config_raw(request: Request) -> dict[str, Any]:
    """Validate raw YAML (syntax + Pydantic schema), atomically write, and hot reload.

    Accepts either raw text/plain YAML body or JSON `{"content": "..."}` / `{"raw_yaml": "..."}`.
    """
    container = _get_container(request)
    raw_bytes = await request.body()
    content_type = (request.headers.get("content-type") or "").lower()

    raw_text: str
    if "application/json" in content_type:
        try:
            parsed_body = json.loads(raw_bytes.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise HTTPException(
                status_code=422,
                detail={
                    "error_code": "E-CFG-YAML",
                    "message": f"请求 JSON 解析失败：{exc}",
                    "line": None,
                    "column": None,
                    "errors": [{"loc": "body", "msg": str(exc), "type": "json_decode"}],
                },
            ) from exc
        if not isinstance(parsed_body, dict) or (
            "content" not in parsed_body and "raw_yaml" not in parsed_body
        ):
            raise HTTPException(
                status_code=422,
                detail={
                    "error_code": "E-CFG-SCHEMA",
                    "message": "请求体必须包含 content 或 raw_yaml 字符串字段",
                    "line": None,
                    "column": None,
                    "errors": [{"loc": "content", "msg": "Field required", "type": "missing"}],
                },
            )
        raw_val = parsed_body.get("content") if "content" in parsed_body else parsed_body.get("raw_yaml")
        if not isinstance(raw_val, str):
            raise HTTPException(
                status_code=422,
                detail={
                    "error_code": "E-CFG-SCHEMA",
                    "message": "YAML 内容必须为字符串",
                    "line": None,
                    "column": None,
                    "errors": [{"loc": "content", "msg": "Input should be a string", "type": "string_type"}],
                },
            )
        raw_text = raw_val
    else:
        try:
            raw_text = raw_bytes.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise HTTPException(
                status_code=422,
                detail={
                    "error_code": "E-CFG-YAML",
                    "message": f"YAML 文本必须为 UTF-8 编码：{exc}",
                    "line": None,
                    "column": None,
                    "errors": [{"loc": "body", "msg": str(exc), "type": "unicode_decode"}],
                },
            ) from exc

    try:
        new_cfg = await container.config_manager.save_raw_yaml(raw_text)
    except ConfigValidationError as exc:
        raise HTTPException(status_code=422, detail=exc.to_detail()) from exc

    container.reload_config(new_cfg)
    return {
        "status": "ok",
        "config": container.config_manager.get_sanitized_config(container.config),
    }


@router.get("/auth/status")
async def auth_status(request: Request) -> dict[str, Any]:
    container = _get_container(request)
    token = container.config.auth.api_token.strip()
    authed = is_request_authenticated(request, token)
    return {
        "auth_required": bool(token),
        "authenticated": authed,
        "media_ticket": build_scoped_ticket(token, "media") if (token and authed) else None,
    }


@router.post("/auth/login")
async def auth_login(body: AuthLoginRequest, request: Request) -> JSONResponse:
    container = _get_container(request)
    expected = container.config.auth.api_token.strip()
    if not expected:
        return JSONResponse(
            {
                "auth_required": False,
                "authenticated": True,
                "media_ticket": None,
                "message": "未开启口令门禁",
            }
        )
    if not verify_api_token(body.token, expected):
        raise HTTPException(
            status_code=401,
            detail={"error_code": ErrorCode.E_AUTH_REQ, "message": "访问口令不正确"},
        )
    max_age_sec = int(container.config.auth.cookie_max_age_days) * 86400
    cookie_val = build_session_cookie_value(expected, max_age_sec=max_age_sec)
    resp = JSONResponse(
        {
            "auth_required": True,
            "authenticated": True,
            "media_ticket": build_scoped_ticket(expected, "media"),
            "message": "解锁成功",
        }
    )
    resp.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=cookie_val,
        max_age=max_age_sec,
        httponly=True,
        samesite="lax",
        secure=is_https_request(request),
        path="/",
    )
    return resp


@router.post("/auth/logout")
async def auth_logout() -> JSONResponse:
    resp = JSONResponse({"authenticated": False, "message": "已退出锁定"})
    resp.delete_cookie(key=SESSION_COOKIE_NAME, path="/")
    return resp


# ---------------------------------------------------------------------------
# Intake & Proposal Workflow Endpoints
# ---------------------------------------------------------------------------


@router.post("/intake/capture", response_model=CaptureResponse)
async def intake_capture(
    request: Request,
    lang: Annotated[str | None, Query()] = None,
) -> CaptureResponse:
    """Lightweight quick-capture intake API for iOS Shortcuts, browser extensions, and scripts.

    Accepts JSON (`{ headword, lang?, context_hint?, notes?, source_url?, extra?, items?, allow_offline_fallback? }`)
    or `text/plain` (`headword` / `headword<TAB>context_hint`). Defaults `allow_offline_fallback=True`
    and immediately triggers background prefetch so cards are warm when opened on mobile/web.
    """
    container = _get_container(request)
    content_type = (request.headers.get("content-type") or "").lower()
    raw_bytes = await request.body()
    allow_offline_fallback = True
    items: list[IntakeItem] = []

    if "application/json" in content_type or (not content_type and raw_bytes.lstrip().startswith(b"{")):
        try:
            payload = json.loads(raw_bytes.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise HTTPException(status_code=400, detail=f"JSON 解析失败：{exc}") from exc
        if not isinstance(payload, dict):
            raise HTTPException(status_code=400, detail="请求体必须为 JSON 对象")

        if "allow_offline_fallback" in payload:
            allow_offline_fallback = bool(payload["allow_offline_fallback"])
        top_lang = str(payload.get("lang") or lang or "").strip() or None

        raw_entries: list[dict[str, Any]]
        if isinstance(payload.get("items"), list):
            raw_entries = [e for e in payload["items"] if isinstance(e, dict)]
        else:
            raw_entries = [payload]

        for entry in raw_entries:
            raw_hw = str(entry.get("headword") or entry.get("word") or entry.get("text") or "").strip()
            if not raw_hw:
                continue
            entry_lang = str(entry.get("lang") or top_lang or "").strip() or None
            entry_hint = str(entry.get("context_hint") or "").strip() or None
            raw_row: dict[str, Any] = {}
            if isinstance(entry.get("extra"), dict):
                raw_row.update(entry["extra"])
            if entry.get("notes"):
                raw_row["notes"] = str(entry["notes"]).strip()
            if entry.get("source_url"):
                raw_row["source_url"] = str(entry["source_url"]).strip()

            lines = [ln.strip() for ln in raw_hw.splitlines() if ln.strip()]
            for line in lines:
                parsed_line = parse_quick_paste(line, default_lang=entry_lang or container.config.runtime.default_lang)
                for p_item in parsed_line:
                    resolved_lang = _detect_capture_lang(p_item.headword, entry_lang, container)
                    items.append(
                        IntakeItem(
                            headword=p_item.headword,
                            lang=resolved_lang,
                            context_hint=entry_hint or p_item.context_hint,
                            raw_row=dict(raw_row),
                        )
                    )
    else:
        try:
            text_body = raw_bytes.decode("utf-8").strip()
        except UnicodeDecodeError as exc:
            raise HTTPException(status_code=400, detail=f"文本编码必须为 UTF-8：{exc}") from exc
        if text_body:
            for p_item in parse_quick_paste(
                text_body, default_lang=lang or container.config.runtime.default_lang
            ):
                resolved_lang = _detect_capture_lang(p_item.headword, lang, container)
                p_item.lang = resolved_lang
                items.append(p_item)

    if not items:
        return CaptureResponse(status="empty", message="未检测到有效词头")

    try:
        summary = await container.intake_service.import_items(
            items,
            default_lang=lang or container.config.runtime.default_lang,
            allow_offline_fallback=allow_offline_fallback,
        )
    except AnkiOfflineError as exc:
        raise HTTPException(
            status_code=503,
            detail={"error_code": exc.error_code, "message": str(exc)},
        ) from exc
    except AnkiRpcError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    for idx, pid in enumerate(summary.proposal_ids):
        prio = (
            PrefetchPriority.P1_WINDOW
            if idx < container.config.runtime.prefetch_window
            else PrefetchPriority.P2_BACKGROUND
        )
        container.scheduler.enqueue(pid, priority=prio, presynthesize_first_tts=False)

    reviewable = await container.workbench_repo.list_proposals(
        statuses=[ProposalStatus.PENDING, ProposalStatus.ENRICHED, ProposalStatus.ERROR]
    )
    pending_count = len(reviewable)

    first_hw = items[0].headword
    first_lang = items[0].lang or container.config.runtime.default_lang
    if summary.imported_count > 0:
        status_label = "queued"
        msg = (
            f"已加入队列：{first_hw}（待审 {pending_count} 词）"
            if summary.imported_count == 1
            else f"已加入 {summary.imported_count} 词至队列（待审 {pending_count} 词）"
        )
    elif summary.skipped_duplicate_count > 0:
        status_label = "duplicate"
        msg = f"词条已存在，已跳过：{first_hw}"
    else:
        status_label = "empty"
        msg = summary.message or "未导入有效词条"

    return CaptureResponse(
        status=status_label,
        headword=first_hw,
        lang=first_lang,
        proposal_id=summary.proposal_ids[0] if summary.proposal_ids else None,
        proposal_ids=summary.proposal_ids,
        imported_count=summary.imported_count,
        skipped_duplicate_count=summary.skipped_duplicate_count,
        pending_count=pending_count,
        message=msg,
    )


@router.post("/intake/paste", response_model=IntakeSummary)
async def intake_paste(body: PasteIntakeRequest, request: Request) -> IntakeSummary:
    container = _get_container(request)
    try:
        summary = await container.intake_service.import_paste(
            body.text,
            default_lang=body.lang,
            allow_offline_fallback=body.allow_offline_fallback,
        )
    except AnkiOfflineError as exc:
        raise HTTPException(
            status_code=503,
            detail={
                "error_code": exc.error_code,
                "message": "Anki 当前未启动，无法实时核对删卡状态；请先开启 Anki，或确认继续离线导入（将改用本地历史记录强制去重）。",
            },
        ) from exc
    except AnkiRpcError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    for pid in summary.proposal_ids:
        container.scheduler.enqueue(
            pid, priority=PrefetchPriority.P2_BACKGROUND, presynthesize_first_tts=False
        )
    return summary


@router.post("/intake/file", response_model=IntakeSummary)
async def intake_file(
    request: Request,
    file: Annotated[UploadFile, File(...)],
    sheet_name: Annotated[str | None, Form()] = None,
    lang: Annotated[str | None, Form()] = None,
    allow_offline_fallback: Annotated[bool, Form()] = False,
) -> IntakeSummary:
    container = _get_container(request)
    raw_bytes = await file.read()
    filename = file.filename or "upload.xlsx"
    try:
        summary = await container.intake_service.import_file_bytes(
            raw_bytes,
            filename=filename,
            sheet_name=sheet_name or container.config.storage.intake_sheet_name,
            default_lang=lang,
            allow_offline_fallback=allow_offline_fallback,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except AnkiOfflineError as exc:
        raise HTTPException(
            status_code=503,
            detail={
                "error_code": exc.error_code,
                "message": "Anki 当前未启动，无法实时核对删卡状态；请先开启 Anki，或确认继续离线导入（将改用本地历史记录强制去重）。",
            },
        ) from exc
    except AnkiRpcError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    for pid in summary.proposal_ids:
        container.scheduler.enqueue(
            pid, priority=PrefetchPriority.P2_BACKGROUND, presynthesize_first_tts=False
        )
    return summary


@router.get("/proposals", response_model=ProposalListResponse)
async def list_proposals(
    request: Request,
    status: Annotated[ProposalStatus | None, Query()] = None,
    mode: Annotated[ProposalMode | None, Query()] = None,
    lang: Annotated[str | None, Query()] = None,
) -> ProposalListResponse:
    container = _get_container(request)
    all_items = await container.workbench_repo.list_proposals(mode=mode, lang=lang)
    for item in all_items:
        container.aggregator.sync_on_demand_options(item)
    counts = {
        "total": len(all_items),
        "pending": sum(1 for p in all_items if p.status == ProposalStatus.PENDING),
        "enriched": sum(1 for p in all_items if p.status == ProposalStatus.ENRICHED),
        "approved": sum(1 for p in all_items if p.status == ProposalStatus.APPROVED),
        "synced": sum(1 for p in all_items if p.status == ProposalStatus.SYNCED),
        "skipped": sum(1 for p in all_items if p.status == ProposalStatus.SKIPPED),
    }
    filtered = [p for p in all_items if status is None or p.status == status]
    return ProposalListResponse(items=filtered, counts=counts)


@router.get("/proposals/{proposal_id}", response_model=CardProposal)
async def get_proposal_fast(
    proposal_id: str,
    request: Request,
    reaggregate: Annotated[bool, Query()] = False,
) -> CardProposal:
    """Fast path (P0): read deterministic L1/L2 + cache immediately, schedule P1 N+3 prefetch.

    When `reaggregate=true` (e.g. right after config hot-reload), re-runs fast L1/L2 + cache
    aggregation under current config without clobbering existing user-edited selected_fields.
    """
    container = _get_container(request)
    proposal = await container.workbench_repo.get_proposal(proposal_id)
    if proposal is None:
        raise HTTPException(status_code=404, detail="Proposal not found")

    if proposal.status == ProposalStatus.PENDING or reaggregate:
        proposal = await container.aggregator.enrich_proposal(proposal, allow_slow_l3=False)
        proposal = await container.workbench_repo.update_proposal(proposal)
        if reaggregate:
            container.event_bus.publish(proposal)
    else:
        container.aggregator.sync_on_demand_options(proposal)

    # Enqueue P0 async slow-path only if always/fallback L3 sources are genuinely pending
    if proposal.parser_trace.pending_l3_dicts:
        container.scheduler.enqueue(
            proposal_id,
            priority=PrefetchPriority.P0_CURRENT,
            allow_slow_l3=True,
            presynthesize_first_tts=True,
        )

    await container.scheduler.schedule_window_around(proposal_id)
    return proposal


@router.post("/proposals/{proposal_id}/reaggregate", response_model=CardProposal)
async def reaggregate_proposal_fast(proposal_id: str, request: Request) -> CardProposal:
    """Re-aggregate an existing proposal under latest hot-reloaded config without blocking on L3."""
    container = _get_container(request)
    proposal = await container.workbench_repo.get_proposal(proposal_id)
    if proposal is None:
        raise HTTPException(status_code=404, detail="Proposal not found")

    proposal = await container.aggregator.enrich_proposal(proposal, allow_slow_l3=False)
    updated = await container.workbench_repo.update_proposal(proposal)
    container.event_bus.publish(updated)
    return updated


@router.post("/proposals/{proposal_id}/clone", response_model=CardProposal)
async def clone_proposal(
    proposal_id: str,
    request: Request,
    body: Annotated[CloneProposalRequest | None, Body()] = None,
) -> CardProposal:
    """Clone an existing proposal for the same headword, reusing its cached candidate pool instantly."""
    container = _get_container(request)
    source = await container.workbench_repo.get_proposal(proposal_id)
    if source is None:
        raise HTTPException(status_code=404, detail="Proposal not found")

    if source.status == ProposalStatus.PENDING:
        source = await container.aggregator.enrich_proposal(source, allow_slow_l3=False)
        source = await container.workbench_repo.update_proposal(source)

    reset_selection = True if body is None else body.reset_selection
    explicit_hint = body.context_hint if body is not None else None

    mapping = container.config.anki.mapping_for_lang(source.lang)
    editable_extra_keys = {item.key for item in mapping.editable_extra_fields}
    cloned_extra = {
        k: v
        for k, v in source.selected_fields.extra.items()
        if k != "reloom_original" and (not reset_selection or k not in editable_extra_keys)
    }
    if reset_selection:
        cloned_selected = SelectedFields(
            headword=source.selected_fields.headword,
            ipa=source.selected_fields.ipa,
            word_audio_uri=source.selected_fields.word_audio_uri,
            pos="",
            definition="",
            example_text="",
            example_translation="",
            example_audio_uri=None,
            extra=cloned_extra,
        )
        cloned_hint = explicit_hint if explicit_hint is not None else None
    else:
        cloned_selected = source.selected_fields.model_copy(
            deep=True, update={"extra": cloned_extra}
        )
        cloned_hint = explicit_hint if explicit_hint is not None else source.context_hint

    existing_cnt = source.existing_anki_count
    if source.mode == ProposalMode.RELOOM or source.status == ProposalStatus.SYNCED:
        existing_cnt = max(existing_cnt, 1)

    now = utc_now_iso()
    cloned = CardProposal(
        proposal_id=str(uuid.uuid4()),
        mode=ProposalMode.CREATE,
        domain=source.domain,
        lang=source.lang,
        context_hint=cloned_hint,
        status=ProposalStatus.ENRICHED,
        anki_note_id=None,
        anki_card_ids=[],
        raw_row=dict(source.raw_row),
        selected_fields=cloned_selected,
        candidates=source.candidates.model_copy(deep=True),
        raw_html_refs=[ref.model_copy(deep=True) for ref in source.raw_html_refs],
        available_on_demand_dicts=[
            opt.model_copy(deep=True) for opt in source.available_on_demand_dicts
        ],
        parser_trace=source.parser_trace.model_copy(deep=True),
        existing_anki_count=existing_cnt,
        allow_duplicate_push=True,
        error_code=None,
        error_message=None,
        created_at=now,
        updated_at=now,
    )
    container.aggregator.sync_on_demand_options(cloned)
    return await container.workbench_repo.create_proposal(cloned)


@router.post("/proposals/{proposal_id}/enrich", response_model=CardProposal)
async def enrich_proposal_full(proposal_id: str, request: Request) -> CardProposal:
    """Explicit full enrichment including L3 LLM extraction when configured."""
    container = _get_container(request)
    proposal = await container.workbench_repo.get_proposal(proposal_id)
    if proposal is None:
        raise HTTPException(status_code=404, detail="Proposal not found")

    proposal = await container.aggregator.enrich_proposal(proposal, allow_slow_l3=True)
    updated = await container.workbench_repo.update_proposal(proposal)
    container.event_bus.publish(updated)
    return updated


@router.delete("/proposals")
async def clear_proposals_by_status(
    request: Request,
    status: Annotated[ProposalStatus, Query(description="Batch-delete proposals matching status")],
) -> dict[str, Any]:
    """Batch-delete queue proposals by status (e.g. SKIPPED) without affecting synced_headwords."""
    if status == ProposalStatus.SYNCED:
        raise HTTPException(
            status_code=400, detail="Cannot batch-delete SYNCED history records via queue cleanup"
        )
    container = _get_container(request)
    deleted_count = await container.workbench_repo.delete_proposals_by_status(status)
    return {"deleted_count": deleted_count, "status": status.value}


@router.delete("/proposals/{proposal_id}")
async def delete_proposal(proposal_id: str, request: Request) -> dict[str, Any]:
    """Remove a single proposal from the workbench queue without touching Anki or synced_headwords."""
    container = _get_container(request)
    deleted = await container.workbench_repo.delete_proposal(proposal_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Proposal not found")
    return {"deleted": True, "proposal_id": proposal_id}


@router.post("/proposals/{proposal_id}/enrich/{dict_id}", response_model=OnDemandEnrichResult)
async def enrich_proposal_with_dict(
    proposal_id: str,
    dict_id: str,
    request: Request,
    body: Annotated[OnDemandEnrichRequest | None, Body()] = None,
) -> OnDemandEnrichResult:
    """Trigger a single on_demand dictionary and merge incrementally without touching selected_fields."""
    container = _get_container(request)
    proposal = await container.workbench_repo.get_proposal(proposal_id)
    if proposal is None:
        raise HTTPException(status_code=404, detail="Proposal not found")

    try:
        result = await container.aggregator.enrich_on_demand(
            proposal, dict_id, fields=body.fields if body else None
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    updated = await container.workbench_repo.update_proposal(result.proposal)
    result.proposal = updated
    container.event_bus.publish(updated)
    return result


@router.delete("/proposals/{proposal_id}/enrich/{dict_id}", response_model=CardProposal)
async def remove_proposal_on_demand_dict(
    proposal_id: str,
    dict_id: str,
    request: Request,
    fields: Annotated[str | None, Query(description="Comma-separated modules to remove")] = None,
) -> CardProposal:
    """Persistently remove candidates contributed by an on_demand dictionary (all or subset)."""
    container = _get_container(request)
    proposal = await container.workbench_repo.get_proposal(proposal_id)
    if proposal is None:
        raise HTTPException(status_code=404, detail="Proposal not found")

    parsed_fields = [f.strip() for f in fields.split(",") if f.strip()] if fields else None
    try:
        proposal = container.aggregator.remove_on_demand(proposal, dict_id, fields=parsed_fields)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    updated = await container.workbench_repo.update_proposal(proposal)
    container.event_bus.publish(updated)
    return updated


@router.get("/proposals/{proposal_id}/raw-html")
async def get_proposal_raw_html(proposal_id: str, request: Request) -> dict[str, Any]:
    container = _get_container(request)
    proposal = await container.workbench_repo.get_proposal(proposal_id)
    if proposal is None:
        raise HTTPException(status_code=404, detail="Proposal not found")

    entries = await container.aggregator.fetch_raw_html_entries(proposal)
    token = container.config.auth.api_token.strip()
    if token:
        # Rewrite companion asset URLs to scoped path-ticket form so opaque-origin
        # sandbox="allow-scripts" iframes load CSS/JS/relative images cleanly without cookies.
        for entry in entries:
            dict_id = str(entry.get("dict_id") or "")
            if not dict_id:
                continue
            ticket = build_scoped_ticket(token, f"dict:{dict_id}")
            old_prefix = f"/api/dicts/{dict_id}/assets/"
            new_prefix = f"/api/dicts/{dict_id}/s/{ticket}/assets/"
            base_url = str(entry.get("asset_base_url") or "")
            if base_url.startswith(old_prefix):
                entry["asset_base_url"] = new_prefix + base_url[len(old_prefix) :]
            elif "/assets/" in base_url:
                entry["asset_base_url"] = base_url.replace("/assets/", f"/s/{ticket}/assets/", 1)
            for list_key in ("css_urls", "js_urls"):
                urls = entry.get(list_key)
                if isinstance(urls, list):
                    entry[list_key] = [
                        (
                            new_prefix + u[len(old_prefix) :]
                            if isinstance(u, str) and u.startswith(old_prefix)
                            else (
                                u.replace("/assets/", f"/s/{ticket}/assets/", 1)
                                if isinstance(u, str) and "/assets/" in u
                                else u
                            )
                        )
                        for u in urls
                    ]
    return {"proposal_id": proposal_id, "entries": entries}


@router.patch("/proposals/{proposal_id}", response_model=CardProposal)
async def update_proposal_selection(
    proposal_id: str, body: ProposalUpdateRequest, request: Request
) -> CardProposal:
    container = _get_container(request)
    proposal = await container.workbench_repo.get_proposal(proposal_id)
    if proposal is None:
        raise HTTPException(status_code=404, detail="Proposal not found")

    if body.ipa is not None:
        proposal.selected_fields.ipa = body.ipa
    if body.word_audio_uri is not None:
        proposal.selected_fields.word_audio_uri = body.word_audio_uri or None
    if body.pos is not None:
        proposal.selected_fields.pos = body.pos
    if body.definition is not None:
        proposal.selected_fields.definition = body.definition
    if body.extra is not None:
        sanitized_extra = {k: v for k, v in body.extra.items() if k != "reloom_original"}
        proposal.selected_fields.extra.update(sanitized_extra)

    if body.example_id is not None:
        matched = next(
            (ex for ex in proposal.candidates.examples if ex.id == body.example_id), None
        )
        if matched is None:
            raise HTTPException(status_code=404, detail=f"Example '{body.example_id}' not found")
        proposal.selected_fields.example_text = matched.text
        proposal.selected_fields.example_translation = matched.translation or ""
        if matched.audio_uri:
            proposal.selected_fields.example_audio_uri = matched.audio_uri
        elif container.config.tts.enabled and container.config.tts.auto_generate_on_select:
            tts_uri, _ = await container.tts_service.synthesize_for_text(
                matched.text, lang=proposal.lang
            )
            matched.audio_uri = tts_uri
            proposal.selected_fields.example_audio_uri = tts_uri
        else:
            proposal.selected_fields.example_audio_uri = None
    else:
        if body.example_text is not None:
            proposal.selected_fields.example_text = body.example_text
        if body.example_translation is not None:
            proposal.selected_fields.example_translation = body.example_translation
        if body.example_audio_uri is not None:
            proposal.selected_fields.example_audio_uri = body.example_audio_uri or None
        if body.update_candidate_id:
            for cand in proposal.candidates.examples:
                if cand.id == body.update_candidate_id:
                    if body.example_text is not None:
                        cand.text = body.example_text
                    if body.example_translation is not None:
                        cand.translation = body.example_translation
                    if body.example_audio_uri is not None:
                        cand.audio_uri = body.example_audio_uri or None
                    break

    container.aggregator.sync_on_demand_options(proposal)
    return await container.workbench_repo.update_proposal(proposal)


@router.post("/proposals/{proposal_id}/approve", response_model=CardProposal)
async def approve_proposal(proposal_id: str, request: Request) -> CardProposal:
    """State transition ENRICHED -> APPROVED with required field & TTS readiness guards."""
    container = _get_container(request)
    proposal = await container.workbench_repo.get_proposal(proposal_id)
    if proposal is None:
        raise HTTPException(status_code=404, detail="Proposal not found")

    if proposal.status == ProposalStatus.PENDING:
        proposal = await container.aggregator.enrich_proposal(proposal, allow_slow_l3=False)

    missing: list[str] = []
    if not proposal.selected_fields.headword.strip():
        missing.append("headword")
    if not proposal.selected_fields.definition.strip():
        missing.append("definition")
    if missing:
        raise HTTPException(
            status_code=422,
            detail={
                "message": "Missing required fields before approval",
                "missing_fields": missing,
            },
        )

    reloom_orig = (
        proposal.selected_fields.extra.get("reloom_original")
        if proposal.mode == ProposalMode.RELOOM
        and isinstance(proposal.selected_fields.extra, dict)
        else None
    )
    is_untouched_reloom_no_audio = (
        isinstance(reloom_orig, dict)
        and reloom_orig.get("example_audio_uri") is None
        and str(reloom_orig.get("example_text") or "").strip()
        == proposal.selected_fields.example_text.strip()
    )

    if (
        proposal.selected_fields.example_text.strip()
        and not proposal.selected_fields.example_audio_uri
        and not is_untouched_reloom_no_audio
        and container.config.tts.enabled
        and container.config.tts.auto_generate_on_select
    ):
        tts_uri, _ = await container.tts_service.synthesize_for_text(
            proposal.selected_fields.example_text.strip(), lang=proposal.lang
        )
        proposal.selected_fields.example_audio_uri = tts_uri

    proposal.status = ProposalStatus.APPROVED
    proposal.error_code = None
    proposal.error_message = None
    return await container.workbench_repo.update_proposal(proposal)


@router.post("/proposals/{proposal_id}/skip", response_model=CardProposal)
async def skip_proposal(proposal_id: str, request: Request) -> CardProposal:
    container = _get_container(request)
    proposal = await container.workbench_repo.get_proposal(proposal_id)
    if proposal is None:
        raise HTTPException(status_code=404, detail="Proposal not found")
    proposal.status = ProposalStatus.SKIPPED
    return await container.workbench_repo.update_proposal(proposal)


@router.post("/proposals/{proposal_id}/generate-examples", response_model=CardProposal)
async def generate_examples_for_proposal(proposal_id: str, request: Request) -> CardProposal:
    """Slow-path LLM example generation (G hotkey) + SSE broadcast."""
    container = _get_container(request)
    proposal = await container.workbench_repo.get_proposal(proposal_id)
    if proposal is None:
        raise HTTPException(status_code=404, detail="Proposal not found")

    existing_count = len(proposal.candidates.examples)
    try:
        generated = await container.llm_client.generate_examples(
            headword=proposal.selected_fields.headword,
            lang=proposal.lang,
            context_hint=proposal.context_hint,
            definition=proposal.selected_fields.definition or None,
            count=3,
            id_prefix=f"ai_{existing_count + 1}",
        )
    except LLMFormatError as exc:
        raise HTTPException(
            status_code=422,
            detail={"error_code": exc.error_code, "message": str(exc)},
        ) from exc
    except LLMRequestError as exc:
        status = 504 if exc.is_timeout else (502 if exc.status_code is not None else 503)
        raise HTTPException(
            status_code=status,
            detail={
                "error_code": "E-LLM-REQ",
                "provider": exc.provider,
                "upstream_status": exc.status_code,
                "message": str(exc),
            },
        ) from exc
    except RuntimeError as exc:
        raise HTTPException(
            status_code=503,
            detail={"error_code": "E-LLM-CFG", "message": str(exc)},
        ) from exc
    proposal.candidates.examples.extend(generated)
    updated = await container.workbench_repo.update_proposal(proposal)
    container.event_bus.publish(updated)
    return updated


@router.get("/proposals/{proposal_id}/stream")
async def stream_proposal_events(
    proposal_id: str,
    request: Request,
    once: Annotated[bool, Query()] = False,
) -> StreamingResponse:
    """Slow-path SSE stream pushing L3 extraction, AI examples, and TTS readiness updates."""
    container = _get_container(request)
    proposal = await container.workbench_repo.get_proposal(proposal_id)
    if proposal is None:
        raise HTTPException(status_code=404, detail="Proposal not found")

    async def event_gen():
        yield f"event: proposal_updated\ndata: {proposal.model_dump_json()}\n\n"
        if once:
            return
        async for chunk in container.event_bus.subscribe(proposal_id):
            if await request.is_disconnected():
                break
            yield chunk

    return StreamingResponse(
        event_gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/tts/preview")
async def preview_tts(body: TTSPreviewRequest, request: Request) -> dict[str, Any]:
    """Synthesize & cache TTS audio for arbitrary edited text + voice, returning deterministic URI."""
    container = _get_container(request)
    if not container.config.tts.enabled:
        raise HTTPException(status_code=503, detail="TTS synthesis is disabled in configuration")
    cleaned = body.text.strip()
    if not cleaned:
        raise HTTPException(status_code=400, detail="TTS text cannot be empty")
    resolved_voice = container.tts_service.resolve_voice(body.lang, body.voice)
    try:
        uri, _ = await container.tts_service.synthesize_for_text(
            cleaned, lang=body.lang, voice=resolved_voice
        )
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"TTS 合成失败：{exc}") from exc
    stream_qs = urlencode({"uri": uri, "fallback_text": cleaned, "lang": body.lang})
    return {
        "audio_uri": uri,
        "voice": resolved_voice,
        "stream_url": f"/api/media/stream?{stream_qs}",
    }


@router.get("/media/stream")
async def stream_media(
    request: Request,
    uri: Annotated[str, Query(description="Virtual media URI (mdd://, tts://, local://)")],
    fallback_text: Annotated[str | None, Query()] = None,
    lang: Annotated[str, Query()] = "en",
) -> Response:
    """Stream media directly from MDD BLOB / TTS cache / local file without unpacking .mdd."""
    container = _get_container(request)
    try:
        resolved = await container.media_resolver.resolve(
            uri, fallback_text=fallback_text, lang=lang
        )
    except MediaNotFoundError as exc:
        raise HTTPException(
            status_code=404,
            detail={"error_code": exc.error_code, "message": str(exc)},
        ) from exc

    data = resolved.data
    total_len = len(data)
    headers = {
        "Cache-Control": "public, max-age=3600",
        "Accept-Ranges": "bytes",
        "X-AnkiLoom-Anki-Filename": resolved.anki_filename,
        "X-AnkiLoom-Resolved-Uri": resolved.resolved_uri,
    }
    if resolved.transcoded:
        headers["X-AnkiLoom-Transcoded"] = "true"
    if resolved.fallback_used:
        headers["X-AnkiLoom-Fallback"] = "tts"
    if resolved.error_code:
        headers["X-AnkiLoom-Error-Code"] = resolved.error_code

    # Support HTTP Range requests (206 Partial Content) required by iOS Safari / AppleCoreMedia
    range_header = request.headers.get("range", "").strip()
    if range_header.lower().startswith("bytes=") and total_len > 0:
        spec = range_header[6:].split(",")[0].strip()
        if "-" in spec:
            start_s, end_s = spec.split("-", 1)
            try:
                if start_s == "":
                    suffix_len = int(end_s)
                    start = max(0, total_len - suffix_len)
                    end = total_len - 1
                else:
                    start = int(start_s)
                    end = int(end_s) if end_s else total_len - 1
            except ValueError:
                start, end = 0, total_len - 1
            if start < 0 or start >= total_len or end < start:
                return Response(
                    status_code=416,
                    headers={"Content-Range": f"bytes */{total_len}"},
                )
            end = min(end, total_len - 1)
            chunk = data[start : end + 1]
            headers["Content-Range"] = f"bytes {start}-{end}/{total_len}"
            headers["Content-Length"] = str(len(chunk))
            return Response(
                content=chunk,
                status_code=206,
                media_type=resolved.content_type,
                headers=headers,
            )

    headers["Content-Length"] = str(total_len)
    return Response(content=data, media_type=resolved.content_type, headers=headers)


# ---------------------------------------------------------------------------
# AnkiConnect Sync & Snapshot Endpoints
# ---------------------------------------------------------------------------


def _require_ankiconnect_mode(container: Any, action_label: str) -> None:
    if container.config.anki.delivery_mode == "apkg":
        raise HTTPException(
            status_code=400,
            detail={
                "error_code": ErrorCode.E_MODE_UNSUPPORTED,
                "message": f"当前为 APKG 离线导出模式，{action_label}仅在桌面 AnkiConnect 或 Hybrid 模式可用。",
            },
        )


@router.get("/anki/status")
async def anki_status(request: Request) -> dict[str, Any]:
    container = _get_container(request)
    return await container.anki_sync.check_status()


@router.post("/anki/init")
async def anki_init(request: Request) -> dict[str, Any]:
    container = _get_container(request)
    _require_ankiconnect_mode(container, "初始化桌面 Anki 牌组与模板")
    try:
        res = await container.anki_sync.ensure_anki_ready()
    except AnkiOfflineError as exc:
        raise HTTPException(
            status_code=503, detail={"error_code": exc.error_code, "message": str(exc)}
        ) from exc
    return {
        "created_decks": res.created_decks,
        "skipped_decks": res.skipped_decks,
        "created_models": res.created_models,
        "skipped_models": res.skipped_models,
    }


@router.post("/anki/pull-flagged", response_model=IntakeSummary)
async def anki_pull_flagged(request: Request) -> IntakeSummary:
    container = _get_container(request)
    _require_ankiconnect_mode(container, "Re-loom 旧卡旗标返工")
    try:
        summary = await container.anki_sync.pull_flagged_for_reloom()
    except AnkiOfflineError as exc:
        raise HTTPException(
            status_code=503, detail={"error_code": exc.error_code, "message": str(exc)}
        ) from exc
    except AnkiRpcError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    for pid in summary.proposal_ids:
        container.scheduler.enqueue(
            pid, priority=PrefetchPriority.P2_BACKGROUND, presynthesize_first_tts=False
        )
    return summary


@router.post("/anki/push", response_model=PushSummary)
async def anki_push(request: Request) -> PushSummary:
    container = _get_container(request)
    _require_ankiconnect_mode(container, "AnkiConnect 直推")
    return await container.anki_sync.push_approved()


@router.post("/anki/export-apkg", response_model=ApkgExportSummary)
async def anki_export_apkg(request: Request) -> ApkgExportSummary:
    """Package all APPROVED CREATE proposals + media into an .apkg archive (Option A lifecycle)."""
    container = _get_container(request)
    return await container.apkg_exporter.export_approved()


@router.get("/anki/exports")
async def list_anki_exports(
    request: Request,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> dict[str, Any]:
    container = _get_container(request)
    batches: list[ApkgExportBatch] = await container.workbench_repo.list_export_batches(limit=limit)
    return {"items": [b.model_dump(mode="json") for b in batches]}


@router.get("/anki/exports/{batch_id}/download")
async def download_anki_export(batch_id: str, request: Request) -> FileResponse:
    container = _get_container(request)
    batch = await container.workbench_repo.get_export_batch(batch_id)
    if batch is None:
        raise HTTPException(status_code=404, detail="导出批次不存在")
    file_path = Path(batch.file_path)
    if not file_path.is_file():
        raise HTTPException(status_code=404, detail="导出文件已过期或不存在")
    return FileResponse(
        path=file_path,
        filename=batch.filename,
        media_type="application/octet-stream",
    )


@router.post("/anki/resolve-conflict", response_model=CardProposal)
async def anki_resolve_conflict(body: ResolveConflictRequest, request: Request) -> CardProposal:
    container = _get_container(request)
    try:
        return await container.anki_sync.resolve_conflict(
            body.proposal_id, body.action, existing_note_id=body.existing_note_id
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _read_optional_template_file(file_path: str | None, *, base_dir: Path | None) -> str | None:
    if not file_path or not file_path.strip():
        return None
    raw_p = Path(file_path.strip()).expanduser()
    candidates = [raw_p]
    if not raw_p.is_absolute() and base_dir is not None:
        candidates.insert(0, base_dir / raw_p)
    for cand in candidates:
        if cand.is_file():
            return cand.read_text(encoding="utf-8")
    return None


@router.get("/dicts/{dict_id}/s/{ticket}/assets/{asset_path:path}")
async def get_dict_companion_asset_signed(
    dict_id: str, ticket: str, asset_path: str, request: Request
) -> Response:
    """Scoped-ticket companion asset alias for sandboxed opaque-origin raw-HTML iframes."""
    _ = ticket  # Validated in ApiTokenAuthMiddleware when auth is enabled
    return await get_dict_companion_asset(dict_id, asset_path, request)


@router.get("/dicts/{dict_id}/assets/{asset_path:path}")
async def get_dict_companion_asset(dict_id: str, asset_path: str, request: Request) -> Response:
    """Serve read-only companion CSS/JS/image assets from a dictionary's assets_dir or MDD media."""
    container = _get_container(request)
    source = container.config.dictionaries.get_source(dict_id)
    if source is None:
        raise HTTPException(status_code=404, detail=f"Dictionary '{dict_id}' not found")

    cleaned_rel = asset_path.replace("\\", "/").lstrip("/")
    if not cleaned_rel or ".." in cleaned_rel.split("/"):
        raise HTTPException(status_code=403, detail="Invalid asset path")

    guessed_type, _ = mimetypes.guess_type(cleaned_rel)
    if cleaned_rel.lower().endswith(".css"):
        media_type = "text/css; charset=utf-8"
    elif cleaned_rel.lower().endswith(".js"):
        media_type = "application/javascript; charset=utf-8"
    else:
        media_type = guessed_type or "application/octet-stream"

    if source.assets_dir:
        base_dir = Path(source.assets_dir).expanduser().resolve()
        if base_dir.is_dir():
            target = (base_dir / cleaned_rel).resolve()
            if not target.is_relative_to(base_dir):
                raise HTTPException(status_code=403, detail="Path traversal rejected")
            if target.is_file():
                return Response(
                    content=target.read_bytes(),
                    media_type=media_type,
                    headers={"Cache-Control": "public, max-age=3600"},
                )

    sqlite_path = Path(source.raw_sqlite_path)
    if sqlite_path.is_file():
        store = RawDictStore(sqlite_path, dict_id=source.id)
        blob = await store.get_media(cleaned_rel)
        if blob is not None:
            return Response(
                content=blob,
                media_type=media_type,
                headers={"Cache-Control": "public, max-age=3600"},
            )

    raise HTTPException(status_code=404, detail=f"Asset '{cleaned_rel}' not found for '{dict_id}'")


@router.get("/anki/preview-template")
async def get_anki_preview_template(
    request: Request,
    lang: Annotated[str, Query()] = "en",
) -> dict[str, Any]:
    """Resolve Anki card template & CSS for live preview:
    1. YAML `anki.mappings.<lang>.preview` (inline or local file)
    2. Live AnkiConnect `modelTemplates` + `modelStyling` when note_type != AnkiLoom_Basic
    3. Built-in `AnkiLoom_Basic` fallback
    """
    container = _get_container(request)
    mapping = container.config.anki.mapping_for_lang(lang)
    base_dir = (
        container.config_manager.write_path.parent
        if container.config_manager.write_path is not None
        else Path.cwd()
    )

    builtin_front = ANKILOOM_BASIC_TEMPLATES[0]["Front"]
    builtin_back = ANKILOOM_BASIC_TEMPLATES[0]["Back"]
    builtin_css = ANKILOOM_BASIC_CSS

    # Priority 1: Explicit YAML preview config
    preview_cfg = mapping.preview
    if preview_cfg is not None:
        cfg_front = preview_cfg.front or _read_optional_template_file(
            preview_cfg.front_file, base_dir=base_dir
        )
        cfg_back = preview_cfg.back or _read_optional_template_file(
            preview_cfg.back_file, base_dir=base_dir
        )
        cfg_css = preview_cfg.css or _read_optional_template_file(
            preview_cfg.css_file, base_dir=base_dir
        )
        if cfg_front is not None or cfg_back is not None or cfg_css is not None:
            return {
                "lang": lang.strip().lower() or "en",
                "deck": mapping.deck,
                "note_type": mapping.note_type,
                "card_name": preview_cfg.card_name or "Custom",
                "source": "config",
                "front": cfg_front if cfg_front is not None else builtin_front,
                "back": cfg_back if cfg_back is not None else builtin_back,
                "css": cfg_css if cfg_css is not None else builtin_css,
                "fields": mapping.fields,
                "maps_pos": mapping.maps_pos_field(),
            }

    # Priority 1.5: Exported real Anki Note Type schema JSON (works offline in cloud APKG mode!)
    schema = load_exported_anki_schema(mapping.schema_file, base_dir=base_dir)
    if schema is not None:
        raw_tmpls = schema.get("templates")
        chosen_name = "Custom"
        chosen_front = builtin_front
        chosen_back = builtin_back
        preferred_name = preview_cfg.card_name if preview_cfg else None
        if isinstance(raw_tmpls, list) and raw_tmpls:
            chosen_obj = next(
                (
                    t
                    for t in raw_tmpls
                    if isinstance(t, dict)
                    and preferred_name
                    and (t.get("Name") == preferred_name or t.get("name") == preferred_name)
                ),
                raw_tmpls[0],
            )
            if isinstance(chosen_obj, dict):
                chosen_name = str(chosen_obj.get("Name") or chosen_obj.get("name") or "Custom")
                chosen_front = str(chosen_obj.get("Front") or chosen_obj.get("qfmt") or builtin_front)
                chosen_back = str(chosen_obj.get("Back") or chosen_obj.get("afmt") or builtin_back)
        return {
            "lang": lang.strip().lower() or "en",
            "deck": mapping.deck,
            "note_type": str(schema.get("model_name") or mapping.note_type),
            "card_name": chosen_name,
            "source": "config",
            "front": chosen_front,
            "back": chosen_back,
            "css": str(schema.get("css") if schema.get("css") is not None else builtin_css),
            "fields": mapping.fields,
            "maps_pos": mapping.maps_pos_field(),
        }

    # Priority 2: Live AnkiConnect template fetch for non-builtin note types (skipped in apkg-only mode)
    if (
        container.config.anki.delivery_mode != "apkg"
        and mapping.note_type
        and mapping.note_type != ANKILOOM_BASIC_MODEL
    ):
        try:
            templates, styling = await asyncio.wait_for(
                asyncio.gather(
                    container.anki_client.model_templates(mapping.note_type),
                    container.anki_client.model_styling(mapping.note_type),
                ),
                timeout=2.0,
            )
            if templates:
                preferred_name = preview_cfg.card_name if preview_cfg else None
                chosen_name = (
                    preferred_name
                    if (preferred_name and preferred_name in templates)
                    else next(iter(templates))
                )
                chosen = templates[chosen_name]
                front = chosen.get("Front") or chosen.get("qfmt") or builtin_front
                back = chosen.get("Back") or chosen.get("afmt") or builtin_back
                return {
                    "lang": lang.strip().lower() or "en",
                    "deck": mapping.deck,
                    "note_type": mapping.note_type,
                    "card_name": chosen_name,
                    "source": "anki",
                    "front": front,
                    "back": back,
                    "css": styling or builtin_css,
                    "fields": mapping.fields,
                    "maps_pos": mapping.maps_pos_field(),
                }
        except (TimeoutError, AnkiOfflineError, AnkiRpcError):
            pass

    # Priority 3: Field-aware fallback for custom note_types, or built-in AnkiLoom_Basic
    if mapping.note_type and mapping.note_type != ANKILOOM_BASIC_MODEL:
        fb = _build_field_aware_fallback_templates(mapping)[0]
        return {
            "lang": lang.strip().lower() or "en",
            "deck": mapping.deck,
            "note_type": mapping.note_type,
            "card_name": fb["Name"],
            "source": "builtin",
            "front": fb["Front"],
            "back": fb["Back"],
            "css": builtin_css,
            "fields": mapping.fields,
            "maps_pos": mapping.maps_pos_field(),
        }

    return {
        "lang": lang.strip().lower() or "en",
        "deck": mapping.deck,
        "note_type": mapping.note_type or ANKILOOM_BASIC_MODEL,
        "card_name": ANKILOOM_BASIC_TEMPLATES[0]["Name"],
        "source": "builtin",
        "front": builtin_front,
        "back": builtin_back,
        "css": builtin_css,
        "fields": mapping.fields,
        "maps_pos": mapping.maps_pos_field(),
    }


@router.post("/proposals/{proposal_id}/preview-fields")
async def preview_proposal_fields(
    proposal_id: str,
    request: Request,
    body: Annotated[PreviewFieldsRequest | None, Body()] = None,
) -> dict[str, Any]:
    """Render Anki mapping fields via Jinja2 mapper for live WYSIWYG preview without uploading media."""
    container = _get_container(request)
    proposal = await container.workbench_repo.get_proposal(proposal_id)
    if proposal is None:
        raise HTTPException(status_code=404, detail="Proposal not found")

    draft = proposal.model_copy(deep=True)
    if body is not None:
        if body.pos is not None:
            draft.selected_fields.pos = body.pos
        if body.definition is not None:
            draft.selected_fields.definition = body.definition
        if body.ipa is not None:
            draft.selected_fields.ipa = body.ipa
        if body.word_audio_uri is not None:
            draft.selected_fields.word_audio_uri = body.word_audio_uri or None
        if body.example_text is not None:
            draft.selected_fields.example_text = body.example_text
        if body.example_translation is not None:
            draft.selected_fields.example_translation = body.example_translation
        if body.example_audio_uri is not None:
            draft.selected_fields.example_audio_uri = body.example_audio_uri or None
        if body.extra is not None:
            sanitized_extra = {k: v for k, v in body.extra.items() if k != "reloom_original"}
            draft.selected_fields.extra.update(sanitized_extra)

    media_preview_map: dict[str, str] = {}
    if draft.selected_fields.word_audio_uri:
        media_preview_map[draft.selected_fields.word_audio_uri] = (
            draft.selected_fields.word_audio_uri
        )
    if draft.selected_fields.example_audio_uri:
        media_preview_map[draft.selected_fields.example_audio_uri] = (
            draft.selected_fields.example_audio_uri
        )

    mapping = container.config.anki.mapping_for_lang(draft.lang)
    try:
        rendered = container.anki_sync.mapper.render_fields(
            draft, mapping, media_filename_map=media_preview_map
        )
    except TemplateError as exc:
        raise HTTPException(
            status_code=422,
            detail={
                "error_code": "E-CFG-SCHEMA",
                "message": f"Anki 字段 Jinja2 模板渲染失败：{exc}",
            },
        ) from exc
    return {
        "proposal_id": proposal_id,
        "deck": mapping.deck,
        "note_type": mapping.note_type,
        "fields": rendered,
    }


@router.post("/snapshot/export", response_model=SnapshotResult)
async def snapshot_export(
    request: Request,
    body: Annotated[SnapshotExportRequest | None, Body()] = None,
) -> SnapshotResult:
    container = _get_container(request)
    _require_ankiconnect_mode(container, "导出 Anki 全量快照")
    custom_dir = body.export_dir.strip() if (body and body.export_dir) else None
    custom_decks = body.decks if (body and body.decks) else None
    try:
        return await container.snapshot_exporter.export_xlsx(
            decks=custom_decks,
            export_dir=custom_dir,
        )
    except AnkiOfflineError as exc:
        raise HTTPException(
            status_code=503, detail={"error_code": exc.error_code, "message": str(exc)}
        ) from exc
    except AnkiRpcError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except OSError as exc:
        raise HTTPException(status_code=400, detail=f"导出目录不可写：{exc}") from exc
