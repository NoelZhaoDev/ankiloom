from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from ankiloom.db.cache_repo import DictCacheRepo
from ankiloom.db.connection import open_sqlite_async
from ankiloom.db.workbench_repo import WorkbenchRepo
from ankiloom.models import CardProposal, ProposalStatus, SelectedFields


@pytest.mark.asyncio
async def test_wal_pragmas_enabled(tmp_path: Path) -> None:
    db_path = tmp_path / "workbench.db"
    repo = WorkbenchRepo(db_path)
    await repo.init_db()

    async with open_sqlite_async(db_path) as conn:
        async with conn.execute("PRAGMA journal_mode;") as cur:
            mode = (await cur.fetchone())[0]
        async with conn.execute("PRAGMA busy_timeout;") as cur:
            timeout = (await cur.fetchone())[0]
        async with conn.execute("PRAGMA foreign_keys;") as cur:
            fk = (await cur.fetchone())[0]

    assert str(mode).lower() == "wal"
    assert int(timeout) == 5000
    assert int(fk) == 1


@pytest.mark.asyncio
async def test_wal_50_concurrent_reads_and_writes_zero_lock_errors(tmp_path: Path) -> None:
    """Spec §9.5: Simulate background prefetch writes alongside 50 concurrent queries."""
    wb_repo = WorkbenchRepo(tmp_path / "workbench.db")
    cache_repo = DictCacheRepo(tmp_path / "dict_cache.db")
    await wb_repo.init_db()
    await cache_repo.init_db()

    seeded = [
        CardProposal(
            lang="en",
            selected_fields=SelectedFields(headword=f"word_{i}"),
        )
        for i in range(15)
    ]
    await wb_repo.bulk_create_proposals(seeded)

    async def background_writer(worker_id: int) -> None:
        for step in range(10):
            p = seeded[(worker_id * 3 + step) % len(seeded)]
            fetched = await wb_repo.get_proposal(p.proposal_id)
            assert fetched is not None
            fetched.status = ProposalStatus.ENRICHED
            fetched.selected_fields.definition = f"def-{worker_id}-{step}"
            await wb_repo.update_proposal(fetched)
            await cache_repo.set(
                "mini_dict",
                fetched.selected_fields.headword,
                "1.0.0",
                "L2_CSS",
                {"definition": fetched.selected_fields.definition},
            )

    async def frontend_reader(idx: int) -> int:
        proposals = await wb_repo.list_proposals()
        target = proposals[idx % len(proposals)]
        one = await wb_repo.get_proposal(target.proposal_id)
        assert one is not None
        await cache_repo.get("mini_dict", one.selected_fields.headword, "1.0.0")
        return len(proposals)

    # 3 concurrent writers + 50 concurrent readers hammering SQLite WAL simultaneously
    tasks = [background_writer(w) for w in range(3)] + [frontend_reader(i) for i in range(50)]
    results = await asyncio.gather(*tasks)

    read_counts = results[3:]
    assert all(c == 15 for c in read_counts)
