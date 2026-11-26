from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ankiloom.db.connection import open_sqlite_async
from ankiloom.models import normalize_headword, utc_now_iso

CACHE_SCHEMA = """
CREATE TABLE IF NOT EXISTS dict_entries_cache (
    dict_id TEXT NOT NULL,
    headword_norm TEXT NOT NULL,
    parser_version TEXT NOT NULL,
    tier TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    cached_at TEXT NOT NULL,
    PRIMARY KEY (dict_id, headword_norm, parser_version)
);
"""


class DictCacheRepo:
    """Async SQLite repository for dict_cache.db (WAL enabled)."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)

    async def init_db(self) -> None:
        async with open_sqlite_async(self.db_path) as conn:
            await conn.executescript(CACHE_SCHEMA)
            await conn.commit()

    async def get(
        self, dict_id: str, headword: str, parser_version: str
    ) -> dict[str, Any] | None:
        hw_norm = normalize_headword(headword)
        async with open_sqlite_async(self.db_path) as conn:
            async with conn.execute(
                """
                SELECT payload_json FROM dict_entries_cache
                WHERE dict_id = ? AND headword_norm = ? AND parser_version = ?
                """,
                (dict_id, hw_norm, parser_version),
            ) as cursor:
                row = await cursor.fetchone()
                if row is None:
                    return None
                return json.loads(row["payload_json"])

    async def set(
        self,
        dict_id: str,
        headword: str,
        parser_version: str,
        tier: str,
        payload: dict[str, Any],
    ) -> None:
        hw_norm = normalize_headword(headword)
        now = utc_now_iso()
        encoded = json.dumps(payload, ensure_ascii=False)
        async with open_sqlite_async(self.db_path) as conn:
            await conn.execute(
                """
                INSERT INTO dict_entries_cache (
                    dict_id, headword_norm, parser_version, tier, payload_json, cached_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(dict_id, headword_norm, parser_version) DO UPDATE SET
                    tier = excluded.tier,
                    payload_json = excluded.payload_json,
                    cached_at = excluded.cached_at
                """,
                (dict_id, hw_norm, parser_version, tier, encoded, now),
            )
            await conn.commit()

    async def invalidate_dict(self, dict_id: str) -> int:
        async with open_sqlite_async(self.db_path) as conn:
            cursor = await conn.execute(
                "DELETE FROM dict_entries_cache WHERE dict_id = ?",
                (dict_id,),
            )
            await conn.commit()
            return cursor.rowcount
