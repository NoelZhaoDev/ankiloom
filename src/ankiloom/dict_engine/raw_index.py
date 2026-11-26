from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from ankiloom.db.connection import open_sqlite_async, open_sqlite_sync
from ankiloom.dict_engine.mdict_reader import MDDReader, MDXReader
from ankiloom.models import DictLookupResult, ErrorCode, utc_now_iso

RAW_INDEX_SCHEMA = """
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

CREATE INDEX IF NOT EXISTS idx_entries_key_lower ON entries (key_lower);

CREATE TABLE IF NOT EXISTS links (
    source_key TEXT NOT NULL,
    source_lower TEXT NOT NULL,
    target_key TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_links_source_lower ON links (source_lower);

CREATE TABLE IF NOT EXISTS media (
    path_lower TEXT PRIMARY KEY,
    raw_path TEXT NOT NULL,
    data BLOB NOT NULL
);
"""

_LINK_PREFIX = "@@@LINK="
_ENTRY_SEP = '\n<hr class="ankiloom-entry-sep" />\n'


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
    overwrite: bool = True,
) -> IndexStats:
    """Build a lossless read-only Raw Layer SQLite KV index from .mdx and optional .mdd files."""
    mdx_file = Path(mdx_path)
    out_path = Path(out_sqlite)
    if overwrite and out_path.exists():
        out_path.unlink()
        for suffix in ("-wal", "-shm"):
            sidecar = Path(f"{out_path}{suffix}")
            if sidecar.exists():
                sidecar.unlink()

    mdx_reader = MDXReader(mdx_file)
    resolved_mdds = (
        [Path(p) for p in mdd_paths] if mdd_paths is not None else discover_sibling_mdds(mdx_file)
    )

    entry_count = 0
    link_count = 0
    media_count = 0

    with open_sqlite_sync(out_path, read_only=False) as conn:
        conn.executescript(RAW_INDEX_SCHEMA)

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

            if len(entry_batch) >= 2000:
                conn.executemany(
                    "INSERT INTO entries (key, key_lower, html) VALUES (?, ?, ?)",
                    entry_batch,
                )
                entry_batch.clear()
            if len(link_batch) >= 2000:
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

        for mdd_file in resolved_mdds:
            mdd_reader = MDDReader(mdd_file)
            media_batch: list[tuple[str, str, bytes]] = []
            for raw_path, blob in mdd_reader.iter_resources():
                media_batch.append((normalize_media_path(raw_path), raw_path, blob))
                media_count += 1
                if len(media_batch) >= 500:
                    conn.executemany(
                        "INSERT OR REPLACE INTO media (path_lower, raw_path, data) VALUES (?, ?, ?)",
                        media_batch,
                    )
                    media_batch.clear()
            if media_batch:
                conn.executemany(
                    "INSERT OR REPLACE INTO media (path_lower, raw_path, data) VALUES (?, ?, ?)",
                    media_batch,
                )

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

    return IndexStats(
        sqlite_path=out_path,
        entry_count=entry_count,
        link_count=link_count,
        media_count=media_count,
        dict_title=mdx_reader.header.title,
    )


class RawDictStore:
    """Read-only query interface over a Raw Layer SQLite dictionary index."""

    def __init__(self, sqlite_path: str | Path, dict_id: str) -> None:
        self.sqlite_path = Path(sqlite_path)
        self.dict_id = dict_id

    def lookup_sync(self, query: str, *, max_hops: int = 3) -> DictLookupResult:
        cleaned = query.strip()
        if not cleaned:
            return DictLookupResult(dict_id=self.dict_id, query=query)

        with open_sqlite_sync(self.sqlite_path, read_only=True) as conn:
            current = cleaned
            current_lower = current.lower()
            visited: set[str] = {current_lower}
            hops: list[str] = [current]

            while True:
                rows = conn.execute(
                    "SELECT key, html FROM entries WHERE key_lower = ? ORDER BY id ASC",
                    (current_lower,),
                ).fetchall()
                if rows:
                    combined_html = _ENTRY_SEP.join(str(r["html"]) for r in rows)
                    return DictLookupResult(
                        dict_id=self.dict_id,
                        query=query,
                        resolved_key=str(rows[0]["key"]),
                        html=combined_html,
                        hops=hops,
                    )

                link_row = conn.execute(
                    "SELECT target_key FROM links WHERE source_lower = ? LIMIT 1",
                    (current_lower,),
                ).fetchone()
                if link_row is None:
                    # Dead link if we already followed at least one @@@LINK= hop
                    error_code = ErrorCode.E_MDX_LINK if len(hops) > 1 else None
                    suggestions = self._fuzzy_suggestions_sync(conn, cleaned)
                    return DictLookupResult(
                        dict_id=self.dict_id,
                        query=query,
                        hops=hops,
                        error_code=error_code,
                        suggestions=suggestions,
                    )

                target_key = str(link_row["target_key"]).strip()
                target_lower = target_key.lower()

                # Guard: cycle detected OR hop depth exceeded (> max_hops redirects)
                if target_lower in visited or len(hops) > max_hops:
                    suggestions = self._fuzzy_suggestions_sync(conn, cleaned)
                    return DictLookupResult(
                        dict_id=self.dict_id,
                        query=query,
                        hops=hops + [target_key],
                        error_code=ErrorCode.E_MDX_LINK,
                        suggestions=suggestions,
                    )

                visited.add(target_lower)
                hops.append(target_key)
                current = target_key
                current_lower = target_lower

    def _fuzzy_suggestions_sync(self, conn, query: str, limit: int = 5) -> list[str]:
        suggestions: list[str] = []
        seen: set[str] = set()

        # 1. Exact stem matches
        for stem in _candidate_stems(query):
            row = conn.execute(
                "SELECT key FROM entries WHERE key_lower = ? LIMIT 1", (stem,)
            ).fetchone()
            if row and row["key"] not in seen:
                seen.add(row["key"])
                suggestions.append(str(row["key"]))

        # 2. Prefix fallback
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

    async def lookup(self, query: str, *, max_hops: int = 3) -> DictLookupResult:
        cleaned = query.strip()
        if not cleaned:
            return DictLookupResult(dict_id=self.dict_id, query=query)

        async with open_sqlite_async(self.sqlite_path, read_only=True) as conn:
            current = cleaned
            current_lower = current.lower()
            visited: set[str] = {current_lower}
            hops: list[str] = [current]

            while True:
                async with conn.execute(
                    "SELECT key, html FROM entries WHERE key_lower = ? ORDER BY id ASC",
                    (current_lower,),
                ) as cur:
                    rows = await cur.fetchall()
                if rows:
                    combined_html = _ENTRY_SEP.join(str(r["html"]) for r in rows)
                    return DictLookupResult(
                        dict_id=self.dict_id,
                        query=query,
                        resolved_key=str(rows[0]["key"]),
                        html=combined_html,
                        hops=hops,
                    )

                async with conn.execute(
                    "SELECT target_key FROM links WHERE source_lower = ? LIMIT 1",
                    (current_lower,),
                ) as cur:
                    link_row = await cur.fetchone()

                if link_row is None:
                    error_code = ErrorCode.E_MDX_LINK if len(hops) > 1 else None
                    suggestions = await self._fuzzy_suggestions_async(conn, cleaned)
                    return DictLookupResult(
                        dict_id=self.dict_id,
                        query=query,
                        hops=hops,
                        error_code=error_code,
                        suggestions=suggestions,
                    )

                target_key = str(link_row["target_key"]).strip()
                target_lower = target_key.lower()

                if target_lower in visited or len(hops) > max_hops:
                    suggestions = await self._fuzzy_suggestions_async(conn, cleaned)
                    return DictLookupResult(
                        dict_id=self.dict_id,
                        query=query,
                        hops=hops + [target_key],
                        error_code=ErrorCode.E_MDX_LINK,
                        suggestions=suggestions,
                    )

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
