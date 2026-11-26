from __future__ import annotations

import sqlite3
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path

import aiosqlite

WAL_PRAGMAS: tuple[str, ...] = (
    "PRAGMA journal_mode = WAL;",
    "PRAGMA synchronous = NORMAL;",
    "PRAGMA busy_timeout = 5000;",
    "PRAGMA foreign_keys = ON;",
)


def configure_wal_sync(conn: sqlite3.Connection, *, read_only: bool = False) -> None:
    if read_only:
        conn.execute("PRAGMA busy_timeout = 5000;")
        conn.execute("PRAGMA query_only = ON;")
        return
    for pragma in WAL_PRAGMAS:
        conn.execute(pragma)


async def configure_wal_async(conn: aiosqlite.Connection, *, read_only: bool = False) -> None:
    if read_only:
        await conn.execute("PRAGMA busy_timeout = 5000;")
        await conn.execute("PRAGMA query_only = ON;")
        return
    for pragma in WAL_PRAGMAS:
        await conn.execute(pragma)


@contextmanager
def open_sqlite_sync(db_path: str | Path, *, read_only: bool = False) -> Iterator[sqlite3.Connection]:
    path = Path(db_path)
    if read_only:
        uri = f"file:{path.resolve().as_posix()}?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=5.0)
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(path), timeout=5.0)
    conn.row_factory = sqlite3.Row
    try:
        configure_wal_sync(conn, read_only=read_only)
        yield conn
    finally:
        conn.close()


@asynccontextmanager
async def open_sqlite_async(
    db_path: str | Path, *, read_only: bool = False
) -> AsyncIterator[aiosqlite.Connection]:
    path = Path(db_path)
    if read_only:
        uri = f"file:{path.resolve().as_posix()}?mode=ro"
        conn = await aiosqlite.connect(uri, uri=True, timeout=5.0)
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        conn = await aiosqlite.connect(str(path), timeout=5.0)
    conn.row_factory = aiosqlite.Row
    try:
        await configure_wal_async(conn, read_only=read_only)
        yield conn
    finally:
        await conn.close()
