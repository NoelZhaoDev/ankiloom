from __future__ import annotations

import asyncio
import itertools
import logging
from dataclasses import dataclass
from enum import IntEnum

from ankiloom.config import AppConfig
from ankiloom.db.workbench_repo import WorkbenchRepo
from ankiloom.dict_engine.aggregator import DictionaryAggregator
from ankiloom.media.tts import TTSService
from ankiloom.models import ProposalMode, ProposalStatus
from ankiloom.scheduler.sse import ProposalEventBus

logger = logging.getLogger(__name__)


class PrefetchPriority(IntEnum):
    P0_CURRENT = 0
    P1_WINDOW = 1
    P2_BACKGROUND = 2


@dataclass
class _PrefetchJob:
    proposal_id: str
    allow_slow_l3: bool = True
    presynthesize_first_tts: bool = True


class PrefetchScheduler:
    """Native asyncio 3-tier priority prefetch scheduler (P0 current / P1 N+3 / P2 background).

    Zero external broker dependencies (AGENTS.md §1).
    """

    def __init__(
        self,
        config: AppConfig,
        repo: WorkbenchRepo,
        aggregator: DictionaryAggregator,
        tts_service: TTSService,
        event_bus: ProposalEventBus,
    ) -> None:
        self.config = config
        self.repo = repo
        self.aggregator = aggregator
        self.tts_service = tts_service
        self.event_bus = event_bus

        self._queue: asyncio.PriorityQueue[tuple[int, int, _PrefetchJob]] = asyncio.PriorityQueue()
        self._seq = itertools.count()
        self._in_flight: set[str] = set()
        self._semaphore = asyncio.Semaphore(config.runtime.background_concurrency)
        self._workers: list[asyncio.Task[None]] = []
        self._running = False
        self.started_order: list[tuple[int, str]] = []
        self.processed_order: list[tuple[int, str]] = []

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        worker_count = max(1, self.config.runtime.background_concurrency)
        self._workers = [
            asyncio.create_task(self._worker_loop(), name=f"ankiloom-prefetch-{i}")
            for i in range(worker_count)
        ]

    async def stop(self) -> None:
        self._running = False
        for task in self._workers:
            task.cancel()
        if self._workers:
            await asyncio.gather(*self._workers, return_exceptions=True)
        self._workers.clear()

    def enqueue(
        self,
        proposal_id: str,
        *,
        priority: PrefetchPriority = PrefetchPriority.P2_BACKGROUND,
        allow_slow_l3: bool = True,
        presynthesize_first_tts: bool = True,
    ) -> bool:
        if proposal_id in self._in_flight:
            return False
        self._in_flight.add(proposal_id)
        job = _PrefetchJob(
            proposal_id=proposal_id,
            allow_slow_l3=allow_slow_l3,
            presynthesize_first_tts=presynthesize_first_tts,
        )
        self._queue.put_nowait((int(priority), next(self._seq), job))
        return True

    async def schedule_window_around(self, current_proposal_id: str) -> list[str]:
        """Schedule P1 sliding window (N+1..N+prefetch_window) and P2 remainder."""
        window = self.config.runtime.prefetch_window
        proposals = await self.repo.list_proposals(
            statuses=[ProposalStatus.PENDING, ProposalStatus.ENRICHED]
        )
        ids = [p.proposal_id for p in proposals]
        if current_proposal_id not in ids:
            return []

        idx = ids.index(current_proposal_id)
        scheduled_p1: list[str] = []

        # P1: N+1 .. N+prefetch_window (dict aggregation + first-example TTS for CREATE proposals)
        for next_p in proposals[idx + 1 : idx + 1 + window]:
            needs_tts = (
                next_p.mode != ProposalMode.RELOOM
                and bool(next_p.selected_fields.example_text)
                and not next_p.selected_fields.example_audio_uri
            )
            if next_p.status == ProposalStatus.PENDING or needs_tts:
                if self.enqueue(
                    next_p.proposal_id,
                    priority=PrefetchPriority.P1_WINDOW,
                    allow_slow_l3=True,
                    presynthesize_first_tts=(next_p.mode != ProposalMode.RELOOM),
                ):
                    scheduled_p1.append(next_p.proposal_id)

        # P2: remaining PENDING proposals
        for tail_p in proposals[idx + 1 + window :]:
            if tail_p.status == ProposalStatus.PENDING:
                self.enqueue(
                    tail_p.proposal_id,
                    priority=PrefetchPriority.P2_BACKGROUND,
                    allow_slow_l3=True,
                    presynthesize_first_tts=False,
                )

        return scheduled_p1

    async def process_one_job(self, priority: int, job: _PrefetchJob) -> None:
        self.started_order.append((priority, job.proposal_id))
        try:
            proposal = await self.repo.get_proposal(job.proposal_id)
            if proposal is None:
                return
            if proposal.status in (
                ProposalStatus.APPROVED,
                ProposalStatus.SYNCED,
                ProposalStatus.SKIPPED,
            ):
                return
            initial_updated_at = proposal.updated_at

            changed = False
            has_pending_l3 = bool(proposal.parser_trace.pending_l3_dicts)
            if proposal.status == ProposalStatus.PENDING or (
                job.allow_slow_l3 and has_pending_l3
            ):
                proposal = await self.aggregator.enrich_proposal(
                    proposal, allow_slow_l3=job.allow_slow_l3
                )
                changed = True

            # P1 window pre-synthesizes first example TTS so switching words is <20ms
            # Never auto-overwrite Re-loom cards' existing/empty example audio in background
            if (
                job.presynthesize_first_tts
                and proposal.mode != ProposalMode.RELOOM
                and self.config.tts.enabled
                and self.config.tts.auto_generate_on_select
                and proposal.selected_fields.example_text.strip()
                and not proposal.selected_fields.example_audio_uri
            ):
                try:
                    tts_uri, _ = await self.tts_service.synthesize_for_text(
                        proposal.selected_fields.example_text.strip(),
                        lang=proposal.lang,
                    )
                    proposal.selected_fields.example_audio_uri = tts_uri
                    if proposal.candidates.examples:
                        first = proposal.candidates.examples[0]
                        if first.text == proposal.selected_fields.example_text and not first.audio_uri:
                            first.audio_uri = tts_uri
                    changed = True
                except Exception as exc:
                    logger.debug("TTS prefetch skipped for %s: %s", job.proposal_id, exc)

            if changed:
                # Optimistic CAS save so background prefetch NEVER clobbers concurrent
                # PATCH / APPROVE / SKIP mutations made during enrichment I/O.
                expected_ts = initial_updated_at
                saved = None
                for _ in range(3):
                    saved = await self.repo.update_proposal_if_unmodified(
                        proposal, expected_updated_at=expected_ts
                    )
                    if saved is not None:
                        break
                    latest = await self.repo.get_proposal(job.proposal_id)
                    if latest is None or latest.status in (
                        ProposalStatus.SYNCED,
                        ProposalStatus.SKIPPED,
                    ):
                        return
                    expected_ts = latest.updated_at
                    if latest.status == ProposalStatus.APPROVED:
                        proposal.status = ProposalStatus.APPROVED
                    sf = proposal.selected_fields
                    lsf = latest.selected_fields
                    if lsf.ipa:
                        sf.ipa = lsf.ipa
                    if lsf.word_audio_uri:
                        sf.word_audio_uri = lsf.word_audio_uri
                    if lsf.pos:
                        sf.pos = lsf.pos
                    if lsf.definition:
                        sf.definition = lsf.definition
                    if lsf.example_text:
                        sf.example_text = lsf.example_text
                    if lsf.example_translation:
                        sf.example_translation = lsf.example_translation
                    if lsf.example_audio_uri:
                        sf.example_audio_uri = lsf.example_audio_uri
                    if lsf.extra:
                        sf.extra = {**sf.extra, **lsf.extra}
                if saved is None:
                    return
                proposal = saved
                self.event_bus.publish(proposal)

            self.processed_order.append((priority, job.proposal_id))
        except Exception as exc:
            logger.warning("Prefetch job failed for %s: %s", job.proposal_id, exc)
        finally:
            self._in_flight.discard(job.proposal_id)

    async def _worker_loop(self) -> None:
        while self._running:
            priority, _seq, job = await self._queue.get()
            try:
                if priority == int(PrefetchPriority.P0_CURRENT):
                    # P0 preempts background semaphore immediately
                    await self.process_one_job(priority, job)
                else:
                    async with self._semaphore:
                        await self.process_one_job(priority, job)
            finally:
                self._queue.task_done()

    async def drain(self, timeout: float = 5.0) -> None:
        await asyncio.wait_for(self._queue.join(), timeout=timeout)
