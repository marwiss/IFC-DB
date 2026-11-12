# This file was generated with the assistance of an AI coding tool.
"""A database at its memory limit: a clear error at once, not a query that is tried again and again."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from ifc_db.graph import MemoryLimitExceeded, Neo4jGraph

FULL = "Memory limit exceeded! Attempting to allocate a chunk of 2.00MiB which would put the current use to 257.00MiB"


class TransientError(Exception):
    """As the driver's: tried again in a managed transaction."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class _Driver:
    """A driver whose managed transactions try a transient error again, as the driver does, up to ``tries`` times."""

    execute_query_bookmark_manager = object()

    def __init__(self, error: str, tries: int = 3) -> None:
        self.error, self.tries, self.runs, self.schema = error, tries, 0, 0

    def session(self, database: str | None = None, bookmark_manager: object = None) -> Any:
        driver = self

        class Transaction:
            async def run(self, query: str, params: dict[str, Any]) -> Any:
                driver.runs += 1
                raise TransientError(driver.error)

        class Session:
            async def __aenter__(self) -> Any:
                return self

            async def __aexit__(self, *_: Any) -> None:
                return None

            async def execute_write(self, work: Any) -> Any:
                for attempt in range(driver.tries):
                    try:
                        return await work(Transaction())
                    except TransientError:
                        if attempt == driver.tries - 1:
                            raise

            async def run(self, statement: str) -> Any:
                driver.schema += 1
                raise TransientError(driver.error)

        return Session()


async def test_the_memory_limit_is_not_tried_again(monkeypatch: pytest.MonkeyPatch) -> None:
    async def sleep(seconds: float) -> None:
        return None

    monkeypatch.setattr(asyncio, "sleep", sleep)
    full = _Driver(FULL)
    with pytest.raises(MemoryLimitExceeded, match="the database is at its memory limit: Memory limit exceeded!"):
        await Neo4jGraph(full).run("CREATE (n)")
    assert full.runs == 1
    with pytest.raises(MemoryLimitExceeded):
        await Neo4jGraph(full).ddl("CREATE INDEX ON :Entity(id)")
    assert full.schema == 1
    busy = _Driver("Cannot get unique access to the storage.")
    with pytest.raises(TransientError):
        await Neo4jGraph(busy).run("CREATE (n)")
    assert busy.runs == 3, "another transient error is tried again, as before"
