from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from ankiloom.config import (
    AppConfig,
    DictionariesConfig,
    DictionarySourceConfig,
    LanguageDictionariesConfig,
    RuntimeConfig,
    StorageConfig,
)
from ankiloom.db.cache_repo import DictCacheRepo
from ankiloom.db.workbench_repo import WorkbenchRepo
from ankiloom.dict_engine.aggregator import DictionaryAggregator
from ankiloom.dict_engine.raw_index import build_raw_sqlite
from ankiloom.media.tts import TTSService
from ankiloom.models import CardProposal, ProposalStatus, SelectedFields
from ankiloom.scheduler.queue import PrefetchPriority, PrefetchScheduler
from ankiloom.scheduler.sse import ProposalEventBus

FAKE_TTS = b"ID3\x03\x00\x00\x00\x00\x00\x00\xff\xfb\x90\x11" + b"\x33" * 32


async def _mock_tts(text: str, voice: str, out_path: Path) -> None:
    out_path.write_bytes(FAKE_TTS)


@pytest.mark.asyncio
async def test_three_tier_priority_prefetch_window_and_sse_bus(
    tmp_path: Path, synthetic_mdict_files: tuple[Path, Path]
) -> None:
    mdx_path, _ = synthetic_mdict_files
    dict_sqlite = tmp_path / "mini.sqlite"
    build_raw_sqlite(mdx_path, dict_sqlite)

    cfg = AppConfig(
        storage=StorageConfig(
            sqlite_state_db=str(tmp_path / "wb.db"),
            sqlite_dict_cache_db=str(tmp_path / "cache.db"),
            tts_cache_dir=str(tmp_path / "tts"),
        ),
        runtime=RuntimeConfig(prefetch_window=3, background_concurrency=2),
        dictionaries=DictionariesConfig(
            {
                "en": LanguageDictionariesConfig(
                    sources=[
                        DictionarySourceConfig(
                            id="mini",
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

    repo = WorkbenchRepo(cfg.storage.sqlite_state_db)
    cache = DictCacheRepo(cfg.storage.sqlite_dict_cache_db)
    await repo.init_db()
    await cache.init_db()

    agg = DictionaryAggregator(cfg, cache)
    tts = TTSService(cfg.tts, cfg.storage.tts_cache_dir, synthesizer=_mock_tts)
    bus = ProposalEventBus()
    scheduler = PrefetchScheduler(cfg, repo, agg, tts, bus)

    # Seed 6 proposals: N=0, P1 window=1..3, P2 tail=4..5
    words = ["record", "apple", "run", "records", "recorded", "apple"]
    proposals = [
        CardProposal(lang="en", selected_fields=SelectedFields(headword=w)) for w in words
    ]
    await repo.bulk_create_proposals(proposals)

    # Subscribe SSE listener to proposal[1] BEFORE starting scheduler
    sse_events: list[str] = []

    async def sse_reader() -> None:
        async for chunk in bus.subscribe(proposals[1].proposal_id, heartbeat_sec=2.0):
            if chunk.startswith("event: proposal_updated"):
                sse_events.append(chunk)
                break

    sse_task = asyncio.create_task(sse_reader())
    await asyncio.sleep(0.02)

    # Enqueue P2 first, then P1 window, then P0 current -> P0 must preempt before P1/P2
    scheduler.enqueue(proposals[5].proposal_id, priority=PrefetchPriority.P2_BACKGROUND)
    scheduled_p1 = await scheduler.schedule_window_around(proposals[0].proposal_id)
    assert len(scheduled_p1) == 3
    scheduler.enqueue(proposals[0].proposal_id, priority=PrefetchPriority.P0_CURRENT)

    scheduler.start()
    try:
        await scheduler.drain(timeout=5.0)
        await asyncio.wait_for(sse_task, timeout=3.0)
    finally:
        await scheduler.stop()

    # Verify P0 was dequeued/started first before P1 and P2, and all proposals transitioned to ENRICHED
    assert scheduler.started_order[0] == (
        int(PrefetchPriority.P0_CURRENT),
        proposals[0].proposal_id,
    )
    started_priorities = [prio for prio, _ in scheduler.started_order]
    assert started_priorities == sorted(started_priorities)
    for p in proposals:
        updated = await repo.get_proposal(p.proposal_id)
        assert updated is not None
        assert updated.status == ProposalStatus.ENRICHED

    # Verify SSE bus pushed the enriched proposal event cleanly
    assert len(sse_events) == 1
    assert '"status":"ENRICHED"' in sse_events[0]
