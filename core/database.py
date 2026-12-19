"""Async database layer.

The rest of the bot only talks to the small `Database` interface below, using
portable SQL with `?` placeholders. To add PostgreSQL, subclass `Database`
(e.g. with asyncpg, translating `?` to `$n` and using RETURNING for ids), apply
the statements from core/schema.py, and register it in `create_database`.
"""
import abc
import asyncio
import logging
from pathlib import Path
from typing import Any, Dict, List, NamedTuple, Optional, Sequence, Tuple

import aiosqlite

from core.schema import MIGRATIONS

log = logging.getLogger(__name__)
Params = Sequence[Any]


class Result(NamedTuple):
    lastrowid: Optional[int]
    rowcount: int


class Database(abc.ABC):
    @abc.abstractmethod
    async def connect(self) -> None: ...

    @abc.abstractmethod
    async def close(self) -> None: ...

    @abc.abstractmethod
    async def execute(self, sql: str, params: Params = ()) -> Result: ...

    @abc.abstractmethod
    async def fetchone(self, sql: str, params: Params = ()) -> Optional[Dict[str, Any]]: ...

    @abc.abstractmethod
    async def fetchall(self, sql: str, params: Params = ()) -> List[Dict[str, Any]]: ...

    @abc.abstractmethod
    async def transaction(self, statements: Sequence[Tuple[str, Params]]) -> None:
        """Run several statements atomically."""

    async def fetchval(self, sql: str, params: Params = (), default: Any = None) -> Any:
        row = await self.fetchone(sql, params)
        if not row:
            return default
        value = next(iter(row.values()))
        return default if value is None else value


class SQLiteDatabase(Database):
    def __init__(self, path: str):
        self.path = path
        self._conn: Optional[aiosqlite.Connection] = None
        self._lock = asyncio.Lock()

    async def connect(self) -> None:
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = await aiosqlite.connect(self.path)
        self._conn.row_factory = aiosqlite.Row
        await self._conn.execute("PRAGMA journal_mode=WAL")
        await self._conn.execute("PRAGMA foreign_keys=ON")
        await self._conn.execute("PRAGMA busy_timeout=5000")
        await self._migrate()
        log.info("Database ready (%s)", self.path)

    async def _migrate(self) -> None:
        conn = self._conn
        await conn.execute("CREATE TABLE IF NOT EXISTS schema_version (version INTEGER NOT NULL)")
        cur = await conn.execute("SELECT MAX(version) FROM schema_version")
        row = await cur.fetchone()
        await cur.close()
        current = (row[0] if row else 0) or 0
        for version, statements in MIGRATIONS:
            if version <= current:
                continue
            for stmt in statements:
                await conn.execute(stmt)
            await conn.execute("INSERT INTO schema_version (version) VALUES (?)", (version,))
            await conn.commit()
            log.info("Applied database migration %s", version)

    async def close(self) -> None:
        if self._conn is not None:
            await self._conn.close()
            self._conn = None

    async def execute(self, sql: str, params: Params = ()) -> Result:
        async with self._lock:
            try:
                cur = await self._conn.execute(sql, tuple(params))
                result = Result(cur.lastrowid, cur.rowcount)
                await cur.close()
                await self._conn.commit()
                return result
            except Exception:
                await self._conn.rollback()
                raise

    async def fetchone(self, sql: str, params: Params = ()) -> Optional[Dict[str, Any]]:
        async with self._lock:
            cur = await self._conn.execute(sql, tuple(params))
            row = await cur.fetchone()
            await cur.close()
            return dict(row) if row else None

    async def fetchall(self, sql: str, params: Params = ()) -> List[Dict[str, Any]]:
        async with self._lock:
            cur = await self._conn.execute(sql, tuple(params))
            rows = await cur.fetchall()
            await cur.close()
            return [dict(r) for r in rows]

    async def transaction(self, statements: Sequence[Tuple[str, Params]]) -> None:
        async with self._lock:
            try:
                for sql, params in statements:
                    await self._conn.execute(sql, tuple(params))
                await self._conn.commit()
            except Exception:
                await self._conn.rollback()
                raise


def create_database(url: Optional[str]) -> Database:
    url = (url or "sqlite:///data/bot.db").strip()
    if url.startswith("sqlite:///"):
        return SQLiteDatabase(url[len("sqlite:///"):])
    if "://" not in url:
        return SQLiteDatabase(url)
    scheme = url.split("://", 1)[0]
    raise RuntimeError(
        f"Unsupported DATABASE_URL scheme '{scheme}'. SQLite works out of the box; "
        "see the README section 'Switching to PostgreSQL later'."
    )
