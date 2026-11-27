from __future__ import annotations

from pathlib import Path

from ankiloom.db.connection import open_sqlite_async
from ankiloom.models import (
    CardProposal,
    ProposalMode,
    ProposalStatus,
    normalize_headword,
    utc_now_iso,
)

WORKBENCH_SCHEMA = """
CREATE TABLE IF NOT EXISTS proposals (
    proposal_id TEXT PRIMARY KEY,
    headword TEXT NOT NULL,
    headword_norm TEXT NOT NULL,
    lang TEXT NOT NULL,
    mode TEXT NOT NULL,
    status TEXT NOT NULL,
    anki_note_id INTEGER,
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_proposals_status_created
    ON proposals (status, created_at);

CREATE INDEX IF NOT EXISTS idx_proposals_lang_headword
    ON proposals (lang, headword_norm);

CREATE INDEX IF NOT EXISTS idx_proposals_mode_note
    ON proposals (mode, anki_note_id);

CREATE TABLE IF NOT EXISTS synced_headwords (
    lang TEXT NOT NULL,
    headword_norm TEXT NOT NULL,
    anki_note_id INTEGER,
    synced_at TEXT NOT NULL,
    PRIMARY KEY (lang, headword_norm)
);
"""


class WorkbenchRepo:
    """Async SQLite repository for workbench.db (WAL enabled)."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)

    async def init_db(self) -> None:
        async with open_sqlite_async(self.db_path) as conn:
            await conn.executescript(WORKBENCH_SCHEMA)
            await conn.commit()

    async def create_proposal(self, proposal: CardProposal) -> CardProposal:
        now = utc_now_iso()
        proposal.updated_at = now
        if not proposal.created_at:
            proposal.created_at = now
        headword = proposal.selected_fields.headword
        headword_norm = normalize_headword(headword)
        lang_norm = proposal.lang.strip().lower()
        proposal.lang = lang_norm

        async with open_sqlite_async(self.db_path) as conn:
            await conn.execute(
                """
                INSERT INTO proposals (
                    proposal_id, headword, headword_norm, lang, mode, status,
                    anki_note_id, payload_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    proposal.proposal_id,
                    headword,
                    headword_norm,
                    lang_norm,
                    proposal.mode.value,
                    proposal.status.value,
                    proposal.anki_note_id,
                    proposal.model_dump_json(),
                    proposal.created_at,
                    proposal.updated_at,
                ),
            )
            await conn.commit()
        return proposal

    async def bulk_create_proposals(self, proposals: list[CardProposal]) -> list[CardProposal]:
        if not proposals:
            return []
        now = utc_now_iso()
        rows = []
        for p in proposals:
            p.lang = p.lang.strip().lower()
            if not p.created_at:
                p.created_at = now
            p.updated_at = now
            hw = p.selected_fields.headword
            rows.append(
                (
                    p.proposal_id,
                    hw,
                    normalize_headword(hw),
                    p.lang,
                    p.mode.value,
                    p.status.value,
                    p.anki_note_id,
                    p.model_dump_json(),
                    p.created_at,
                    p.updated_at,
                )
            )
        async with open_sqlite_async(self.db_path) as conn:
            await conn.executemany(
                """
                INSERT INTO proposals (
                    proposal_id, headword, headword_norm, lang, mode, status,
                    anki_note_id, payload_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                rows,
            )
            await conn.commit()
        return proposals

    async def get_proposal(self, proposal_id: str) -> CardProposal | None:
        async with open_sqlite_async(self.db_path) as conn:
            async with conn.execute(
                "SELECT payload_json FROM proposals WHERE proposal_id = ?",
                (proposal_id,),
            ) as cursor:
                row = await cursor.fetchone()
                if row is None:
                    return None
                return CardProposal.model_validate_json(row["payload_json"])

    async def update_proposal(self, proposal: CardProposal) -> CardProposal:
        proposal.updated_at = utc_now_iso()
        hw = proposal.selected_fields.headword
        async with open_sqlite_async(self.db_path) as conn:
            await conn.execute(
                """
                UPDATE proposals
                SET headword = ?,
                    headword_norm = ?,
                    lang = ?,
                    mode = ?,
                    status = ?,
                    anki_note_id = ?,
                    payload_json = ?,
                    updated_at = ?
                WHERE proposal_id = ?
                """,
                (
                    hw,
                    normalize_headword(hw),
                    proposal.lang.strip().lower(),
                    proposal.mode.value,
                    proposal.status.value,
                    proposal.anki_note_id,
                    proposal.model_dump_json(),
                    proposal.updated_at,
                    proposal.proposal_id,
                ),
            )
            await conn.commit()
        return proposal

    async def list_proposals(
        self,
        *,
        statuses: list[ProposalStatus] | None = None,
        mode: ProposalMode | None = None,
        lang: str | None = None,
        limit: int | None = None,
    ) -> list[CardProposal]:
        clauses: list[str] = []
        params: list[object] = []
        if statuses:
            placeholders = ",".join("?" for _ in statuses)
            clauses.append(f"status IN ({placeholders})")
            params.extend(s.value for s in statuses)
        if mode is not None:
            clauses.append("mode = ?")
            params.append(mode.value)
        if lang is not None:
            clauses.append("lang = ?")
            params.append(lang.strip().lower())

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        limit_sql = f"LIMIT {int(limit)}" if limit is not None else ""
        sql = f"SELECT payload_json FROM proposals {where_sql} ORDER BY created_at ASC, rowid ASC {limit_sql}"

        async with open_sqlite_async(self.db_path) as conn:
            async with conn.execute(sql, params) as cursor:
                rows = await cursor.fetchall()
                return [CardProposal.model_validate_json(r["payload_json"]) for r in rows]

    async def is_headword_known(self, lang: str, headword: str) -> bool:
        """Return True if headword already exists in synced_headwords or active create proposals."""
        lang_norm = lang.strip().lower()
        hw_norm = normalize_headword(headword)
        async with open_sqlite_async(self.db_path) as conn:
            async with conn.execute(
                "SELECT 1 FROM synced_headwords WHERE lang = ? AND headword_norm = ? LIMIT 1",
                (lang_norm, hw_norm),
            ) as cursor:
                if await cursor.fetchone() is not None:
                    return True
            async with conn.execute(
                """
                SELECT 1 FROM proposals
                WHERE lang = ? AND headword_norm = ? AND mode = 'create'
                  AND status IN ('PENDING', 'ENRICHED', 'APPROVED', 'SYNCED')
                LIMIT 1
                """,
                (lang_norm, hw_norm),
            ) as cursor:
                return await cursor.fetchone() is not None

    async def get_active_headwords(self, lang: str) -> set[str]:
        """Return headwords currently active in local intake queue (PENDING/ENRICHED/APPROVED)."""
        lang_norm = lang.strip().lower()
        active: set[str] = set()
        async with open_sqlite_async(self.db_path) as conn:
            async with conn.execute(
                """
                SELECT headword_norm FROM proposals
                WHERE lang = ? AND mode = 'create'
                  AND status IN ('PENDING', 'ENRICHED', 'APPROVED')
                """,
                (lang_norm,),
            ) as cursor:
                for row in await cursor.fetchall():
                    active.add(row["headword_norm"])
        return active

    async def get_known_headwords(self, lang: str) -> set[str]:
        lang_norm = lang.strip().lower()
        known: set[str] = set()
        async with open_sqlite_async(self.db_path) as conn:
            async with conn.execute(
                "SELECT headword_norm FROM synced_headwords WHERE lang = ?",
                (lang_norm,),
            ) as cursor:
                for row in await cursor.fetchall():
                    known.add(row["headword_norm"])
            async with conn.execute(
                """
                SELECT headword_norm FROM proposals
                WHERE lang = ? AND mode = 'create'
                  AND status IN ('PENDING', 'ENRICHED', 'APPROVED', 'SYNCED')
                """,
                (lang_norm,),
            ) as cursor:
                for row in await cursor.fetchall():
                    known.add(row["headword_norm"])
        return known

    async def record_synced_headword(
        self, lang: str, headword: str, anki_note_id: int | None = None
    ) -> None:
        lang_norm = lang.strip().lower()
        hw_norm = normalize_headword(headword)
        now = utc_now_iso()
        async with open_sqlite_async(self.db_path) as conn:
            await conn.execute(
                """
                INSERT INTO synced_headwords (lang, headword_norm, anki_note_id, synced_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(lang, headword_norm) DO UPDATE SET
                    anki_note_id = excluded.anki_note_id,
                    synced_at = excluded.synced_at
                """,
                (lang_norm, hw_norm, anki_note_id, now),
            )
            await conn.commit()

    async def delete_proposal(self, proposal_id: str) -> bool:
        """Delete a single proposal from workbench queue without touching synced_headwords."""
        async with open_sqlite_async(self.db_path) as conn:
            cursor = await conn.execute(
                "DELETE FROM proposals WHERE proposal_id = ?",
                (proposal_id,),
            )
            await conn.commit()
            return cursor.rowcount > 0

    async def delete_proposals_by_status(self, status: ProposalStatus) -> int:
        """Batch-delete proposals by status (e.g. SKIPPED) without touching synced_headwords."""
        async with open_sqlite_async(self.db_path) as conn:
            cursor = await conn.execute(
                "DELETE FROM proposals WHERE status = ?",
                (status.value,),
            )
            await conn.commit()
            return cursor.rowcount

    async def get_active_reloom_note_ids(self) -> set[int]:
        async with open_sqlite_async(self.db_path) as conn:
            async with conn.execute(
                """
                SELECT anki_note_id FROM proposals
                WHERE mode = 'reloom' AND anki_note_id IS NOT NULL
                  AND status IN ('PENDING', 'ENRICHED', 'APPROVED')
                """
            ) as cursor:
                rows = await cursor.fetchall()
                return {int(r["anki_note_id"]) for r in rows}
