# This file was generated with the assistance of an AI coding tool.
"""What the importer and the exporter need of a graph database, and a way to give it to them.

The importer and the exporter only run parameterised Cypher and read rows back, so a graph is anything with an async
``run(query, **params)`` that returns the rows as dicts: :class:`Graph`. :class:`Neo4jGraph` is that over the official
``neo4j`` driver (the ``neo4j`` extra), which speaks to Neo4j and to Memgraph alike. :func:`ensure_schema` makes the
constraints and indexes the queries rely on, in either database's words. The Cypher is portable: no APOC, and no
``elementId()`` or ``id()`` as keys.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Mapping
from typing import Any, Literal, Protocol

Dialect = Literal["neo4j", "memgraph"]

UNIQUE = (("Model", "id"), ("Entity", "id"), ("StepBlock", "id"), ("Object", "id"))
INDEXED = (("Entity", "GlobalId"), ("Entity", "model_id"), ("Object", "model_id"))
POINT_INDEXED = (("Entity", "bbox_centre"),)  # the spatial layer, ifc_db.spatial
FORM_VERSION = 2  # the version of the graph's shape on every Model, raised when the shape changes
WHOLE = "(m.imported_at IS NOT NULL OR m.state = 'done')"  # is_whole, in Cypher, for a Model bound to m
_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9_]*$")
_ALREADY = ("already exists", "alreadyexists", "equivalentschemarulealreadyexists", "constraintalreadyexists")


def is_whole(model: Mapping[str, Any]) -> bool:
    """Whether a model is all in the graph. The import sets ``imported_at`` on the ``Model`` when the last record is in,
    and takes it away when an import starts anew. A model from before that mark is whole when its ``state`` is
    ``done``; that rule goes with the next major version."""
    return model.get("imported_at") is not None or model.get("state") == "done"


class Graph(Protocol):
    """A graph database to the importer and the exporter: parameterised Cypher in, rows out."""

    async def run(self, query: str, /, **params: Any) -> list[dict[str, Any]]: ...


class SchemaGraph(Protocol):
    """A graph database to :func:`ensure_schema`: one schema statement at a time, outside any transaction, where one
    that exists already is no error."""

    async def ddl(self, statement: str) -> None: ...


DDL_ATTEMPTS = 8


class MemoryLimitExceeded(RuntimeError):
    """The database refused a query at its memory limit, as Memgraph does with ``--memory-limit``. It is not tried
    again, for the memory stays full until something is taken out."""


def _at_memory_limit(exc: Exception) -> bool:
    """Whether a transient error is Memgraph's "Memory limit exceeded"."""
    return "transient" in type(exc).__name__.lower() and "memory limit exceeded" in str(exc).lower()


def _refused(exc: Exception) -> MemoryLimitExceeded:
    return MemoryLimitExceeded(f"the database is at its memory limit: {getattr(exc, 'message', None) or exc}")


class Neo4jGraph:
    """A :class:`Graph` over the official async driver (``neo4j.AsyncGraphDatabase.driver``), for Neo4j and Memgraph."""

    def __init__(self, driver: Any, database: str | None = None) -> None:
        self.driver = driver
        self.database = database

    async def run(self, query: str, /, **params: Any) -> list[dict[str, Any]]:
        """The query in a write transaction that the driver tries again on a transient error, as ``execute_query``
        does, but not at the memory limit, which raises :class:`MemoryLimitExceeded` at once."""

        async def work(tx: Any) -> list[dict[str, Any]]:
            try:
                return [record.data() async for record in await tx.run(query, params)]
            except Exception as exc:
                if _at_memory_limit(exc):
                    raise _refused(exc) from exc  # no driver error, so the driver does not try it again
                raise

        bookmarks = self.driver.execute_query_bookmark_manager  # as execute_query has it
        async with self.driver.session(database=self.database, bookmark_manager=bookmarks) as session:
            return await session.execute_write(work)

    async def ddl(self, statement: str) -> None:
        """A schema statement outside any transaction, which Memgraph asks for. One that exists already is no error.
        A transient error is tried again for about half a minute, waiting twice as long each time: Memgraph changes its
        schema only with sole access to the storage, and refuses while other queries run. The memory limit raises
        :class:`MemoryLimitExceeded` at once."""
        for attempt in range(DDL_ATTEMPTS):
            try:
                async with self.driver.session(database=self.database) as session:
                    await (await session.run(statement)).consume()
                return
            except Exception as exc:
                message = str(exc).lower()
                if any(marker in message for marker in _ALREADY):
                    return
                if _at_memory_limit(exc):
                    raise _refused(exc) from exc
                if "transient" not in type(exc).__name__.lower() or attempt == DDL_ATTEMPTS - 1:
                    raise
                await asyncio.sleep(0.25 * 2**attempt)


def schema_statements(dialect: Dialect) -> list[str]:
    """The constraints and indexes, in the dialect's words. Neo4j backs a unique constraint with an index; Memgraph does
    not, so it gets one beside it."""
    statements: list[str] = []
    for label, prop in UNIQUE:
        _check(label, prop)
        if dialect == "neo4j":
            statements.append(
                f"CREATE CONSTRAINT {label}_{prop}_unique IF NOT EXISTS FOR (n:{label}) REQUIRE n.{prop} IS UNIQUE"
            )
        else:
            statements += [f"CREATE CONSTRAINT ON (n:{label}) ASSERT n.{prop} IS UNIQUE", _index(dialect, label, prop)]
    statements += [_index(dialect, label, prop) for label, prop in INDEXED]
    statements += [_point_index(dialect, label, prop) for label, prop in POINT_INDEXED]
    return statements


def _point_index(dialect: Dialect, label: str, prop: str) -> str:
    _check(label, prop)
    if dialect == "neo4j":
        return f"CREATE POINT INDEX {label}_{prop}_point IF NOT EXISTS FOR (n:{label}) ON (n.{prop})"
    return f"CREATE POINT INDEX ON :{label}({prop})"


async def rebuild_point_indexes(graph: SchemaGraph, dialect: Dialect) -> None:
    """Make the point indexes anew, after points have been set. Memgraph 3.14 does not keep a point index up to date:
    a point set after the index was made is not found through it, so the index is dropped and made again there. Neo4j
    keeps its indexes up to date, so nothing is done."""
    if dialect != "memgraph":
        return
    for label, prop in POINT_INDEXED:
        _check(label, prop)
        try:
            await graph.ddl(f"DROP POINT INDEX ON :{label}({prop})")
        except Exception as exc:
            if "not exist" not in str(exc).lower() and "doesn't exist" not in str(exc).lower():
                raise
        await graph.ddl(_point_index(dialect, label, prop))


def _index(dialect: Dialect, label: str, prop: str) -> str:
    _check(label, prop)
    if dialect == "neo4j":
        return f"CREATE INDEX {label}_{prop}_index IF NOT EXISTS FOR (n:{label}) ON (n.{prop})"
    return f"CREATE INDEX ON :{label}({prop})"


def _check(*names: str) -> None:
    for name in names:
        if not _NAME.match(name):
            raise ValueError(f"not an identifier: {name!r}")


async def ensure_schema(graph: SchemaGraph, dialect: Dialect) -> None:
    """Make the constraints and indexes that the importer's and the exporter's queries rely on."""
    for statement in schema_statements(dialect):
        await graph.ddl(statement)
