# This file was generated with the assistance of an AI coding tool.
"""A database at its memory limit: a clear error at once, and a model that is ``failed`` with nothing of it left, or
with an error that says what is left.

The fast tests use a graph of their own. The last one runs a Memgraph with ``--memory-limit`` when
``IFC_DB_TEST_MEMGRAPH=1``.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from ifc_db import files
from ifc_db.files import CLEANUP_ATTEMPTS, CLEANUP_BATCH, import_file
from ifc_db.graph import MemoryLimitExceeded, Neo4jGraph
from tests.conftest import FIXTURES_DIR, MEMGRAPH_IMAGE, Target, connected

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


class _Full:
    """A graph whose memory is full: the load is refused, and so is each step after it the first ``refusals`` times,
    or always."""

    def __init__(self, refusals: int, *, never: str = "") -> None:
        self.refusals, self.never, self.asked = refusals, never, []
        self.left = {"blocks": 150, "nodes": 250}

    async def run(self, query: str, /, **params: Any) -> list[dict[str, Any]]:
        if query.startswith("MERGE (m:Model {id: $id}) ON CREATE"):
            return [{"state": "running", "new": True}]
        if "CREATE (n:" in query:
            raise MemoryLimitExceeded("the database is at its memory limit: " + FULL)
        if "SET m.state = 'failed'" in query or "DETACH DELETE" in query:
            if self.never and self.never in query:
                raise MemoryLimitExceeded("still full")
            if self.refusals:
                self.refusals -= 1
                raise MemoryLimitExceeded("still full")
        self.asked.append((query, params))
        if "DETACH DELETE" in query:
            kind = "blocks" if "StepBlock" in query else "nodes"
            assert params["limit"] == CLEANUP_BATCH
            taken = min(params["limit"], self.left[kind])
            self.left[kind] -= taken
            return [{"n": taken}]
        return []


def _one_record(records: Path) -> None:
    entity = {"t": "n", "step": 1, "labels": ["IfcProject", "IfcRoot"], "props": {"ifc_class": "IfcProject"}}
    records.write_text(json.dumps(entity) + "\n", encoding="utf-8")


async def _fake_conversion(source: Path, records: Path, **_: Any) -> dict[str, Any]:
    _one_record(records)
    return {"schema": "IFC4"}


@pytest.fixture
def no_waiting(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[float]]:
    waits: list[float] = []

    async def sleep(seconds: float) -> None:
        waits.append(seconds)

    monkeypatch.setattr(asyncio, "sleep", sleep)
    monkeypatch.setattr(files, "convert_file", _fake_conversion)
    yield waits


async def test_the_model_is_failed_after_what_was_loaded_is_out(no_waiting: list[float]) -> None:
    graph = _Full(refusals=2)
    with pytest.raises(MemoryLimitExceeded):
        await import_file(graph, Path("big.ifc"), "m")
    assert graph.left == {"blocks": 0, "nodes": 0}
    assert no_waiting == [0.5, 1.0], "a refused step is tried again after a short wait"
    steps = [
        "delete" if "DETACH DELETE" in query else "failed" if "SET m.state = 'failed'" in query else "load"
        for query, _ in graph.asked
    ]
    assert steps == ["load"] + ["delete"] * 10 + ["failed"], "the state comes after the cleanup"
    query, params = graph.asked[-1]
    assert "REMOVE m.imported_at" in query
    assert params["error"] == "MemoryLimitExceeded: the database is at its memory limit: " + FULL


async def test_a_cleanup_that_fails_is_in_the_error(no_waiting: list[float]) -> None:
    graph = _Full(refusals=0, never="Entity")
    with pytest.raises(MemoryLimitExceeded, match="Memory limit exceeded"):  # the first error goes on
        await import_file(graph, Path("big.ifc"), "m")
    assert graph.left == {"blocks": 0, "nodes": 250}
    assert len(no_waiting) == CLEANUP_ATTEMPTS - 1
    query, params = graph.asked[-1]
    assert "SET m.state = 'failed'" in query
    assert params["error"] == (
        "MemoryLimitExceeded: the database is at its memory limit: " + FULL + "; then what was loaded could not all "
        "be taken out, and parts of it are left: MemoryLimitExceeded: still full"
    )


async def test_a_model_that_cannot_be_marked_says_so_on_the_error(no_waiting: list[float]) -> None:
    graph = _Full(refusals=0, never="SET m.state")
    with pytest.raises(MemoryLimitExceeded, match="Memory limit exceeded") as raised:
        await import_file(graph, Path("big.ifc"), "m")
    assert graph.left == {"blocks": 0, "nodes": 0}
    assert raised.value.__notes__ == ["The model could not be marked failed: MemoryLimitExceeded: still full"]


# A Memgraph with little memory, and a file that does not fit in it

LIMIT_MB = 256
TEXT = 100_000  # characters in each of the file's long texts
TEXTS = 4_000  # about 400 MB of text, more than the limit


def _big_file(path: Path) -> Path:
    """An IFC file of long texts, which the graph holds as they are."""
    head = (FIXTURES_DIR / "two_spaces.ifc").read_text(encoding="utf-8").split("DATA;\n")[0]
    with path.open("w", encoding="utf-8") as out:
        out.write(head + "DATA;\n#1=IFCPROJECT('0000000000000000000RW8',$,'Big',$,$,$,$,$,$);\n")
        for step in range(2, TEXTS + 2):
            text = f"{step:08d}" + "x" * (TEXT - 8)
            out.write(f"#{step}=IFCPROPERTYSINGLEVALUE('P{step}','{text}',$,$);\n")
        out.write("ENDSEC;\nEND-ISO-10303-21;\n")
    return path


@pytest.fixture(scope="module")
def small_memgraph() -> Iterator[Target]:
    if os.environ.get("IFC_DB_TEST_MEMGRAPH") != "1":
        pytest.skip("Memgraph is tried with IFC_DB_TEST_MEMGRAPH=1")
    from testcontainers.core.container import DockerContainer
    from testcontainers.core.wait_strategies import LogMessageWaitStrategy

    container = (
        DockerContainer(MEMGRAPH_IMAGE)
        .with_command(f"--memory-limit={LIMIT_MB}")
        .with_name(f"ifclpg-memlimit-{os.getpid()}")
        .with_exposed_ports(7687)
        .waiting_for(LogMessageWaitStrategy(re.compile(r"You are running Memgraph")).with_startup_timeout(120))
    )
    with container:
        uri = f"bolt://{container.get_container_host_ip()}:{container.get_exposed_port(7687)}"
        yield Target("memgraph", uri, ("", ""))


class _Timed:
    """A graph that notes when it was first refused at the memory limit."""

    def __init__(self, graph: Any) -> None:
        self.graph, self.refused = graph, 0.0

    async def run(self, query: str, /, **params: Any) -> list[dict[str, Any]]:
        try:
            return await self.graph.run(query, **params)
        except MemoryLimitExceeded:
            self.refused = self.refused or time.perf_counter()
            raise


@pytest.mark.integration
async def test_a_file_that_does_not_fit_fails_clearly_and_leaves_nothing(
    small_memgraph: Target, tmp_path: Path
) -> None:
    pytest.importorskip("ifcopenshell", reason="IfcOpenShell is not installed")
    big = _big_file(tmp_path / "big.ifc")
    try:
        async with connected(small_memgraph) as graph:
            timed = _Timed(graph)
            with pytest.raises(MemoryLimitExceeded):
                await import_file(timed, big, "big")
            seconds = time.perf_counter() - timed.refused
            assert seconds < 60, f"the error came {seconds:.0f} s after the first refusal"
            rows = await graph.run("MATCH (m:Model {id: 'big'}) RETURN m.state AS state, m.error AS error")
            assert rows[0]["state"] == "failed"
            error = rows[0]["error"]
            assert error.startswith("MemoryLimitExceeded: the database is at its memory limit")
            left = await graph.run("MATCH (n) WHERE n:Entity OR n:StepBlock RETURN count(n) AS n")
            assert left[0]["n"] == 0 or "parts of it are left" in error
            small = await import_file(graph, FIXTURES_DIR / "two_spaces.ifc", "small")
            assert small["state"] == "done"
    finally:
        big.unlink()
