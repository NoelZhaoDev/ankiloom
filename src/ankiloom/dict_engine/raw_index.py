from __future__ import annotations

import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from ankiloom.db.connection import open_sqlite_async, open_sqlite_sync
from ankiloom.dict_engine.mdict_reader import MDDReader, MDXReader
from ankiloom.models import DictLookupResult, ErrorCode, utc_now_iso

RAW_INDEX_TABLES_SQL = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    key TEXT NOT NULL,
    key_lower TEXT NOT NULL,
    html TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS links (
    source_key TEXT NOT NULL,
    source_lower TEXT NOT NULL,
    target_key TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS media (
    path_lower TEXT PRIMARY KEY,
    raw_path TEXT NOT NULL,
    data BLOB NOT NULL
);
"""

RAW_INDEX_INDEXES_SQL = """
CREATE INDEX IF NOT EXISTS idx_entries_key_lower ON entries (key_lower);
CREATE INDEX IF NOT EXISTS idx_links_source_lower ON links (source_lower);
"""

RAW_INDEX_SCHEMA = RAW_INDEX_TABLES_SQL + "\n" + RAW_INDEX_INDEXES_SQL

_LINK_PREFIX = "@@@LINK="
_ENTRY_SEP = '\n<hr class="ankiloom-entry-sep" />\n'
DEFAULT_MAX_LINK_TARGETS = 20


def _dedupe_link_targets(raw_targets: list[str], *, exclude_lower: set[str] | None = None) -> list[str]:
    seen: set[str] = set(exclude_lower) if exclude_lower else set()
    out: list[str] = []
    for raw in raw_targets:
        cleaned = raw.strip()
        low = cleaned.lower()
        if cleaned and low not in seen:
            seen.add(low)
            out.append(cleaned)
    return out


def normalize_media_path(resource_path: str) -> str:
    cleaned = resource_path.strip().replace("\\", "/")
    cleaned = re.sub(r"^/+", "", cleaned)
    return cleaned.lower()


def _candidate_stems(word: str) -> list[str]:
    w = word.strip().lower()
    stems: list[str] = []
    if len(w) > 4 and w.endswith("ies"):
        stems.append(w[:-3] + "y")
    if len(w) > 4 and w.endswith("ing"):
        base = w[:-3]
        stems.append(base)
        stems.append(base + "e")
        if len(base) >= 3 and base[-1] == base[-2]:
            stems.append(base[:-1])
    if len(w) > 3 and w.endswith("ed"):
        base = w[:-2]
        stems.append(base)
        stems.append(w[:-1])
        if len(base) >= 3 and base[-1] == base[-2]:
            stems.append(base[:-1])
    if len(w) > 3 and w.endswith("es"):
        stems.append(w[:-2])
    if len(w) > 2 and w.endswith("s"):
        stems.append(w[:-1])
    return list(dict.fromkeys(s for s in stems if s and s != w))


@dataclass(frozen=True)
class IndexStats:
    sqlite_path: Path
    entry_count: int
    link_count: int
    media_count: int
    dict_title: str
    elapsed_sec: float = 0.0


def discover_sibling_mdds(mdx_path: Path) -> list[Path]:
    stem = mdx_path.with_suffix("")
    candidates: list[Path] = []
    primary = mdx_path.with_suffix(".mdd")
    if primary.exists():
        candidates.append(primary)
    idx = 1
    while True:
        part = Path(f"{stem}.{idx}.mdd")
        if part.exists():
            candidates.append(part)
            idx += 1
        else:
            break
    return candidates


def build_raw_sqlite(
    mdx_path: str | Path,
    out_sqlite: str | Path,
    *,
    mdd_paths: list[str | Path] | None = None,
    include_mdd: bool = True,
    overwrite: bool = True,
    on_progress: Callable[[str], None] | None = None,
) -> IndexStats:
    """Build a lossless read-only Raw Layer SQLite KV index from .mdx and optional .mdd files."""
    t0 = time.perf_counter()
    mdx_file = Path(mdx_path)
    out_path = Path(out_sqlite)
    if overwrite and out_path.exists():
        out_path.unlink()
        for suffix in ("-wal", "-shm"):
            sidecar = Path(f"{out_path}{suffix}")
            if sidecar.exists():
                sidecar.unlink()

    mdx_reader = MDXReader(mdx_file)
    if not include_mdd:
        resolved_mdds: list[Path] = []
    elif mdd_paths is not None:
        resolved_mdds = [Path(p) for p in mdd_paths]
    else:
        resolved_mdds = discover_sibling_mdds(mdx_file)

    entry_count = 0
    link_count = 0
    media_count = 0

    with open_sqlite_sync(out_path, read_only=False) as conn:
        # Fast bulk-load settings during one-time offline index creation, restored to WAL before close
        conn.execute("PRAGMA synchronous = OFF;")
        conn.execute("PRAGMA journal_mode = MEMORY;")
        conn.execute("PRAGMA temp_store = MEMORY;")
        conn.execute("PRAGMA cache_size = -64000;")
        conn.executescript(RAW_INDEX_TABLES_SQL)

        entry_batch: list[tuple[str, str, str]] = []
        link_batch: list[tuple[str, str, str]] = []

        for key, html in mdx_reader.iter_entries():
            stripped = html.strip()
            if stripped.startswith(_LINK_PREFIX):
                target = stripped[len(_LINK_PREFIX) :].strip()
                link_batch.append((key, key.strip().lower(), target))
                link_count += 1
            else:
                entry_batch.append((key, key.strip().lower(), html))
                entry_count += 1

            if len(entry_batch) >= 5000:
                conn.executemany(
                    "INSERT INTO entries (key, key_lower, html) VALUES (?, ?, ?)",
                    entry_batch,
                )
                entry_batch.clear()
                if on_progress and (entry_count % 20000 == 0):
                    on_progress(
                        f"MDX progress: entries={entry_count}, links={link_count} ({time.perf_counter() - t0:.1f}s)"
                    )
            if len(link_batch) >= 5000:
                conn.executemany(
                    "INSERT INTO links (source_key, source_lower, target_key) VALUES (?, ?, ?)",
                    link_batch,
                )
                link_batch.clear()

        if entry_batch:
            conn.executemany(
                "INSERT INTO entries (key, key_lower, html) VALUES (?, ?, ?)",
                entry_batch,
            )
        if link_batch:
            conn.executemany(
                "INSERT INTO links (source_key, source_lower, target_key) VALUES (?, ?, ?)",
                link_batch,
            )
        conn.commit()
        if on_progress:
            on_progress(
                f"MDX done: entries={entry_count}, links={link_count} ({time.perf_counter() - t0:.1f}s)"
            )

        for mdd_file in resolved_mdds:
            mdd_reader = MDDReader(mdd_file)
            media_batch: list[tuple[str, str, bytes]] = []
            for raw_path, blob in mdd_reader.iter_resources():
                media_batch.append((normalize_media_path(raw_path), raw_path, blob))
                media_count += 1
                if len(media_batch) >= 2000:
                    conn.executemany(
                        "INSERT OR REPLACE INTO media (path_lower, raw_path, data) VALUES (?, ?, ?)",
                        media_batch,
                    )
                    media_batch.clear()
                    if on_progress and (media_count % 20000 == 0):
                        on_progress(
                            f"MDD progress ({mdd_file.name}): media={media_count} ({time.perf_counter() - t0:.1f}s)"
                        )
            if media_batch:
                conn.executemany(
                    "INSERT OR REPLACE INTO media (path_lower, raw_path, data) VALUES (?, ?, ?)",
                    media_batch,
                )
            conn.commit()
            if on_progress:
                on_progress(
                    f"MDD done ({mdd_file.name}): media={media_count} ({time.perf_counter() - t0:.1f}s)"
                )

        # Build secondary indexes once after bulk insert
        conn.executescript(RAW_INDEX_INDEXES_SQL)

        meta_rows = [
            ("dict_title", mdx_reader.header.title),
            ("encoding", mdx_reader.header.encoding),
            ("source_mdx", mdx_file.name),
            ("entry_count", str(entry_count)),
            ("link_count", str(link_count)),
            ("media_count", str(media_count)),
            ("built_at", utc_now_iso()),
        ]
        conn.executemany("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", meta_rows)
        conn.commit()
        # Restore standard WAL + NORMAL durability mode
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA synchronous = NORMAL;")

    elapsed = time.perf_counter() - t0
    return IndexStats(
        sqlite_path=out_path,
        entry_count=entry_count,
        link_count=link_count,
        media_count=media_count,
        dict_title=mdx_reader.header.title,
        elapsed_sec=elapsed,
    )


class RawDictStore:
    """Read-only query interface over a Raw Layer SQLite dictionary index."""

    def __init__(self, sqlite_path: str | Path, dict_id: str) -> None:
        self.sqlite_path = Path(sqlite_path)
        self.dict_id = dict_id

    def lookup_sync(
        self,
        query: str,
        *,
        max_hops: int = 3,
        max_link_targets: int = DEFAULT_MAX_LINK_TARGETS,
    ) -> DictLookupResult:
        cleaned = query.strip()
        if not cleaned:
            return DictLookupResult(dict_id=self.dict_id, query=query)

        cleaned_lower = cleaned.lower()
        target_cap = max(1, max_link_targets)

        with open_sqlite_sync(self.sqlite_path, read_only=True) as conn:
            direct_rows = conn.execute(
                "SELECT id, key, html FROM entries WHERE key_lower = ? ORDER BY (key = ?) DESC, id ASC",
                (cleaned_lower, cleaned),
            ).fetchall()

            collected_rows: list[tuple[int, str, str]] = []
            seen_entry_ids: set[int] = set()
            for r in direct_rows:
                eid = int(r["id"])
                if eid not in seen_entry_ids:
                    seen_entry_ids.add(eid)
                    collected_rows.append((eid, str(r["key"]), str(r["html"])))

            initial_link_rows = conn.execute(
                "SELECT target_key FROM links WHERE source_lower = ? ORDER BY (source_key = ?) DESC, rowid ASC",
                (cleaned_lower, cleaned),
            ).fetchall()
            initial_targets = _dedupe_link_targets(
                [str(r["target_key"]) for r in initial_link_rows]
            )

            resolved_paths: list[list[str]] = []
            linked_entry_keys: list[str] = []
            first_failure_hops: list[str] | None = None
            resolved_targets_count = 0

            for init_target in initial_targets:
                if resolved_targets_count >= target_cap:
                    break
                init_lower = init_target.lower()
                if init_lower == cleaned_lower:
                    if first_failure_hops is None:
                        first_failure_hops = [cleaned, init_target]
                    continue

                branch_rows, branch_hops = self._resolve_link_branch_sync(
                    conn,
                    start_key=cleaned,
                    start_lower=cleaned_lower,
                    first_target=init_target,
                    max_hops=max_hops,
                )
                if branch_rows:
                    added_any = False
                    for eid, ekey, ehtml in branch_rows:
                        if eid not in seen_entry_ids:
                            seen_entry_ids.add(eid)
                            collected_rows.append((eid, ekey, ehtml))
                            added_any = True
                    if added_any:
                        resolved_targets_count += 1
                        resolved_paths.append(branch_hops)
                        first_key = branch_rows[0][1]
                        if first_key not in linked_entry_keys:
                            linked_entry_keys.append(first_key)
                elif first_failure_hops is None:
                    first_failure_hops = branch_hops

            if collected_rows:
                combined_html = _ENTRY_SEP.join(html for _, _, html in collected_rows)
                if direct_rows:
                    resolved_key = str(direct_rows[0]["key"])
                    hops = [cleaned] + linked_entry_keys
                elif len(resolved_paths) == 1:
                    resolved_key = collected_rows[0][1]
                    hops = resolved_paths[0]
                else:
                    resolved_key = cleaned
                    hops = [cleaned] + linked_entry_keys
                return DictLookupResult(
                    dict_id=self.dict_id,
                    query=query,
                    resolved_key=resolved_key,
                    html=combined_html,
                    hops=hops,
                )

            if initial_targets:
                suggestions = self._fuzzy_suggestions_sync(conn, cleaned)
                return DictLookupResult(
                    dict_id=self.dict_id,
                    query=query,
                    hops=first_failure_hops or [cleaned],
                    error_code=ErrorCode.E_MDX_LINK,
                    suggestions=suggestions,
                )

            suggestions = self._fuzzy_suggestions_sync(conn, cleaned)
            return DictLookupResult(
                dict_id=self.dict_id,
                query=query,
                hops=[cleaned],
                error_code=None,
                suggestions=suggestions,
            )

    def _resolve_link_branch_sync(
        self,
        conn,
        *,
        start_key: str,
        start_lower: str,
        first_target: str,
        max_hops: int,
    ) -> tuple[list[tuple[int, str, str]], list[str]]:
        current = first_target
        current_lower = current.lower()
        visited: set[str] = {start_lower, current_lower}
        hops: list[str] = [start_key, current]

        while True:
            rows = conn.execute(
                "SELECT id, key, html FROM entries WHERE key_lower = ? ORDER BY (key = ?) DESC, id ASC",
                (current_lower, current),
            ).fetchall()
            if rows:
                return [(int(r["id"]), str(r["key"]), str(r["html"])) for r in rows], hops

            link_row = conn.execute(
                "SELECT target_key FROM links WHERE source_lower = ? ORDER BY (source_key = ?) DESC, rowid ASC LIMIT 1",
                (current_lower, current),
            ).fetchone()
            if link_row is None:
                return [], hops

            target_key = str(link_row["target_key"]).strip()
            target_lower = target_key.lower()
            if not target_key or target_lower in visited or len(hops) > max_hops:
                return [], hops + ([target_key] if target_key else [])

            visited.add(target_lower)
            hops.append(target_key)
            current = target_key
            current_lower = target_lower

    def _fuzzy_suggestions_sync(self, conn, query: str, limit: int = 5) -> list[str]:
        suggestions: list[str] = []
        seen: set[str] = set()

        for stem in _candidate_stems(query):
            row = conn.execute(
                "SELECT key FROM entries WHERE key_lower = ? LIMIT 1", (stem,)
            ).fetchone()
            if row and row["key"] not in seen:
                seen.add(row["key"])
                suggestions.append(str(row["key"]))

        if len(suggestions) < limit:
            prefix = query.strip().lower()[:4]
            if prefix:
                rows = conn.execute(
                    "SELECT DISTINCT key FROM entries WHERE key_lower LIKE ? ORDER BY key_lower ASC LIMIT ?",
                    (f"{prefix}%", limit),
                ).fetchall()
                for row in rows:
                    key_str = str(row["key"])
                    if key_str not in seen:
                        seen.add(key_str)
                        suggestions.append(key_str)
                        if len(suggestions) >= limit:
                            break
        return suggestions

    def get_media_sync(self, resource_path: str) -> bytes | None:
        norm = normalize_media_path(resource_path)
        with open_sqlite_sync(self.sqlite_path, read_only=True) as conn:
            row = conn.execute(
                "SELECT data FROM media WHERE path_lower = ? LIMIT 1", (norm,)
            ).fetchone()
            return bytes(row["data"]) if row is not None else None

    async def lookup(
        self,
        query: str,
        *,
        max_hops: int = 3,
        max_link_targets: int = DEFAULT_MAX_LINK_TARGETS,
    ) -> DictLookupResult:
        cleaned = query.strip()
        if not cleaned:
            return DictLookupResult(dict_id=self.dict_id, query=query)

        cleaned_lower = cleaned.lower()
        target_cap = max(1, max_link_targets)

        async with open_sqlite_async(self.sqlite_path, read_only=True) as conn:
            async with conn.execute(
                "SELECT id, key, html FROM entries WHERE key_lower = ? ORDER BY (key = ?) DESC, id ASC",
                (cleaned_lower, cleaned),
            ) as cur:
                direct_rows = await cur.fetchall()

            collected_rows: list[tuple[int, str, str]] = []
            seen_entry_ids: set[int] = set()
            for r in direct_rows:
                eid = int(r["id"])
                if eid not in seen_entry_ids:
                    seen_entry_ids.add(eid)
                    collected_rows.append((eid, str(r["key"]), str(r["html"])))

            async with conn.execute(
                "SELECT target_key FROM links WHERE source_lower = ? ORDER BY (source_key = ?) DESC, rowid ASC",
                (cleaned_lower, cleaned),
            ) as cur:
                initial_link_rows = await cur.fetchall()

            initial_targets = _dedupe_link_targets(
                [str(r["target_key"]) for r in initial_link_rows]
            )

            resolved_paths: list[list[str]] = []
            linked_entry_keys: list[str] = []
            first_failure_hops: list[str] | None = None
            resolved_targets_count = 0

            for init_target in initial_targets:
                if resolved_targets_count >= target_cap:
                    break
                init_lower = init_target.lower()
                if init_lower == cleaned_lower:
                    if first_failure_hops is None:
                        first_failure_hops = [cleaned, init_target]
                    continue

                branch_rows, branch_hops = await self._resolve_link_branch_async(
                    conn,
                    start_key=cleaned,
                    start_lower=cleaned_lower,
                    first_target=init_target,
                    max_hops=max_hops,
                )
                if branch_rows:
                    added_any = False
                    for eid, ekey, ehtml in branch_rows:
                        if eid not in seen_entry_ids:
                            seen_entry_ids.add(eid)
                            collected_rows.append((eid, ekey, ehtml))
                            added_any = True
                    if added_any:
                        resolved_targets_count += 1
                        resolved_paths.append(branch_hops)
                        first_key = branch_rows[0][1]
                        if first_key not in linked_entry_keys:
                            linked_entry_keys.append(first_key)
                elif first_failure_hops is None:
                    first_failure_hops = branch_hops

            if collected_rows:
                combined_html = _ENTRY_SEP.join(html for _, _, html in collected_rows)
                if direct_rows:
                    resolved_key = str(direct_rows[0]["key"])
                    hops = [cleaned] + linked_entry_keys
                elif len(resolved_paths) == 1:
                    resolved_key = collected_rows[0][1]
                    hops = resolved_paths[0]
                else:
                    resolved_key = cleaned
                    hops = [cleaned] + linked_entry_keys
                return DictLookupResult(
                    dict_id=self.dict_id,
                    query=query,
                    resolved_key=resolved_key,
                    html=combined_html,
                    hops=hops,
                )

            if initial_targets:
                suggestions = await self._fuzzy_suggestions_async(conn, cleaned)
                return DictLookupResult(
                    dict_id=self.dict_id,
                    query=query,
                    hops=first_failure_hops or [cleaned],
                    error_code=ErrorCode.E_MDX_LINK,
                    suggestions=suggestions,
                )

            suggestions = await self._fuzzy_suggestions_async(conn, cleaned)
            return DictLookupResult(
                dict_id=self.dict_id,
                query=query,
                hops=[cleaned],
                error_code=None,
                suggestions=suggestions,
            )

    async def _resolve_link_branch_async(
        self,
        conn,
        *,
        start_key: str,
        start_lower: str,
        first_target: str,
        max_hops: int,
    ) -> tuple[list[tuple[int, str, str]], list[str]]:
        current = first_target
        current_lower = current.lower()
        visited: set[str] = {start_lower, current_lower}
        hops: list[str] = [start_key, current]

        while True:
            async with conn.execute(
                "SELECT id, key, html FROM entries WHERE key_lower = ? ORDER BY (key = ?) DESC, id ASC",
                (current_lower, current),
            ) as cur:
                rows = await cur.fetchall()
            if rows:
                return [(int(r["id"]), str(r["key"]), str(r["html"])) for r in rows], hops

            async with conn.execute(
                "SELECT target_key FROM links WHERE source_lower = ? ORDER BY (source_key = ?) DESC, rowid ASC LIMIT 1",
                (current_lower, current),
            ) as cur:
                link_row = await cur.fetchone()
            if link_row is None:
                return [], hops

            target_key = str(link_row["target_key"]).strip()
            target_lower = target_key.lower()
            if not target_key or target_lower in visited or len(hops) > max_hops:
                return [], hops + ([target_key] if target_key else [])

            visited.add(target_lower)
            hops.append(target_key)
            current = target_key
            current_lower = target_lower

    async def _fuzzy_suggestions_async(self, conn, query: str, limit: int = 5) -> list[str]:
        suggestions: list[str] = []
        seen: set[str] = set()

        for stem in _candidate_stems(query):
            async with conn.execute(
                "SELECT key FROM entries WHERE key_lower = ? LIMIT 1", (stem,)
            ) as cur:
                row = await cur.fetchone()
            if row and row["key"] not in seen:
                seen.add(row["key"])
                suggestions.append(str(row["key"]))

        if len(suggestions) < limit:
            prefix = query.strip().lower()[:4]
            if prefix:
                async with conn.execute(
                    "SELECT DISTINCT key FROM entries WHERE key_lower LIKE ? ORDER BY key_lower ASC LIMIT ?",
                    (f"{prefix}%", limit),
                ) as cur:
                    rows = await cur.fetchall()
                for row in rows:
                    key_str = str(row["key"])
                    if key_str not in seen:
                        seen.add(key_str)
                        suggestions.append(key_str)
                        if len(suggestions) >= limit:
                            break
        return suggestions

    async def get_media(self, resource_path: str) -> bytes | None:
        norm = normalize_media_path(resource_path)
        async with open_sqlite_async(self.sqlite_path, read_only=True) as conn:
            async with conn.execute(
                "SELECT data FROM media WHERE path_lower = ? LIMIT 1", (norm,)
            ) as cur:
                row = await cur.fetchone()
            return bytes(row["data"]) if row is not None else None
