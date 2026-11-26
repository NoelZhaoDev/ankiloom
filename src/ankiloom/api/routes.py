from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field

from ankiloom.anki.client import AnkiOfflineError, AnkiRpcError
from ankiloom.anki.sync_service import PushSummary
from ankiloom.llm.client import LLMFormatError, LLMRequestError
from ankiloom.media.resolver import MediaNotFoundError
from ankiloom.models import (
    CardProposal,
    IntakeSummary,
    ProposalMode,
    ProposalStatus,
)
from ankiloom.scheduler.queue import PrefetchPriority
from ankiloom.snapshot.exporter import SnapshotResult

router = APIRouter(prefix="/api")


class PasteIntakeRequest(BaseModel):
    text: str = Field(min_length=1)
    lang: str | None = None
    allow_offline_fallback: bool = False


class ProposalUpdateRequest(BaseModel):
    ipa: str | None = None
    word_audio_uri: str | None = None
    definition: str | None = None
    example_id: str | None = None
    example_text: str | None = None
    example_translation: str | None = None
    example_audio_uri: str | None = None
    extra: dict[str, Any] | None = None


class ProposalListResponse(BaseModel):
    items: list[CardProposal]
    counts: dict[str, int]


class ResolveConflictRequest(BaseModel):
    proposal_id: str
    action: str
    existing_note_id: int | None = None


def _get_container(request: Request):
    return request.app.state.container


@router.get("/health")
async def health(request: Request) -> dict[str, Any]:
    container = _get_container(request)
    return {
        "status": "ok",
        "default_lang": container.config.runtime.default_lang,
        "ffmpeg_available": container.media_resolver.is_ffmpeg_available(),
        "tts_enabled": container.config.tts.enabled,
    }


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
async def get_proposal_fast(proposal_id: str, request: Request) -> CardProposal:
    """Fast path (P0): read deterministic L1/L2 + cache immediately, schedule P1 N+3 prefetch."""
    container = _get_container(request)
    proposal = await container.workbench_repo.get_proposal(proposal_id)
    if proposal is None:
        raise HTTPException(status_code=404, detail="Proposal not found")

    if proposal.status == ProposalStatus.PENDING:
        proposal = await container.aggregator.enrich_proposal(proposal, allow_slow_l3=False)
        proposal = await container.workbench_repo.update_proposal(proposal)

    # If an L3 slow source exists for this lang and wasn't run yet, queue P0 async slow-path
    has_l3 = any(
        s.tier == "L3_LLM"
        for s in container.config.dictionaries.sources_for_lang(proposal.lang)
    )
    if has_l3 and proposal.parser_trace.tier_used != "L3_LLM":
        container.scheduler.enqueue(
            proposal_id,
            priority=PrefetchPriority.P0_CURRENT,
            allow_slow_l3=True,
            presynthesize_first_tts=True,
        )

    await container.scheduler.schedule_window_around(proposal_id)
    return proposal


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


@router.get("/proposals/{proposal_id}/raw-html")
async def get_proposal_raw_html(proposal_id: str, request: Request) -> dict[str, Any]:
    container = _get_container(request)
    proposal = await container.workbench_repo.get_proposal(proposal_id)
    if proposal is None:
        raise HTTPException(status_code=404, detail="Proposal not found")

    entries = await container.aggregator.fetch_raw_html_entries(proposal)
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
    if body.definition is not None:
        proposal.selected_fields.definition = body.definition
    if body.extra is not None:
        proposal.selected_fields.extra.update(body.extra)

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

    if (
        proposal.selected_fields.example_text.strip()
        and not proposal.selected_fields.example_audio_uri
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

    headers = {
        "Cache-Control": "public, max-age=3600",
        "X-AnkiLoom-Anki-Filename": resolved.anki_filename,
        "X-AnkiLoom-Resolved-Uri": resolved.resolved_uri,
    }
    if resolved.transcoded:
        headers["X-AnkiLoom-Transcoded"] = "true"
    if resolved.fallback_used:
        headers["X-AnkiLoom-Fallback"] = "tts"
    if resolved.error_code:
        headers["X-AnkiLoom-Error-Code"] = resolved.error_code

    return Response(content=resolved.data, media_type=resolved.content_type, headers=headers)


# ---------------------------------------------------------------------------
# AnkiConnect Sync & Snapshot Endpoints
# ---------------------------------------------------------------------------


@router.get("/anki/status")
async def anki_status(request: Request) -> dict[str, Any]:
    container = _get_container(request)
    return await container.anki_sync.check_status()


@router.post("/anki/init")
async def anki_init(request: Request) -> dict[str, Any]:
    container = _get_container(request)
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
    return await container.anki_sync.push_approved()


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


@router.post("/snapshot/export", response_model=SnapshotResult)
async def snapshot_export(request: Request) -> SnapshotResult:
    container = _get_container(request)
    try:
        return await container.snapshot_exporter.export_xlsx()
    except AnkiOfflineError as exc:
        raise HTTPException(
            status_code=503, detail={"error_code": exc.error_code, "message": str(exc)}
        ) from exc
    except AnkiRpcError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
