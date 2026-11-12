# This file was generated with the assistance of an AI coding tool.
"""Memgraph's own backend: today's graph by default, and the richer form, which reads back as Neo4j's form.

These run on a Memgraph and a Neo4j of their own, for this module alone, when ``IFC_DB_TEST_MEMGRAPH=1``.
"""

from __future__ import annotations

import json
import os
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any

import pytest

from ifc_db.backends.memgraph import RICH_FORM_VERSION, MemgraphBackend, neo4j_form
from ifc_db.equivalence import compare_files
from ifc_db.exporter import export_records
from ifc_db.files import export_file, import_file
from ifc_db.graph import FORM_VERSION
from tests.conftest import FIXTURES_DIR, Target, connected, database

pytestmark = pytest.mark.integration
pytest.importorskip("ifcopenshell", reason="IfcOpenShell is not installed")
pytest.importorskip("neo4j", reason="the neo4j extra is not installed")

from tests.test_lossless import COMMENTS_AND_LAYOUT, EVERY_KIND_OF_VALUE, RAW_BYTES, exchange  # noqa: E402
from tests.test_snapshots import SNAPSHOTS, _graph, _record  # noqa: E402

FIXTURES = sorted(path.stem for path in FIXTURES_DIR.glob("*.ifc"))
MODEL = "m"  # as the snapshots have it


@pytest.fixture(scope="module")
def memgraph_target() -> Iterator[Target]:
    if os.environ.get("IFC_DB_TEST_MEMGRAPH") != "1":
        pytest.skip("Memgraph is tried with IFC_DB_TEST_MEMGRAPH=1")
    with database("memgraph", "backend") as found:
        yield found


@pytest.fixture
async def memgraph(memgraph_target: Target) -> AsyncIterator[Any]:
    async with connected(memgraph_target) as graph:
        yield graph


def _snapshot(fixture: str, form: str) -> dict[str, Any]:
    return json.loads((SNAPSHOTS / f"{fixture}-{form}.json").read_text(encoding="utf-8"))


async def _records(backend: MemgraphBackend, tmp_path: Path) -> list[str]:
    out = tmp_path / "records.jsonl"
    await export_records(backend, MODEL, out)
    return [_record(line) for line in out.read_text(encoding="utf-8").splitlines()]


@pytest.mark.parametrize("fixture", FIXTURES)
async def test_by_default_the_graph_and_the_records_are_todays(memgraph: Any, fixture: str, tmp_path: Path) -> None:
    backend = MemgraphBackend(memgraph)
    await import_file(backend, FIXTURES_DIR / f"{fixture}.ifc", MODEL, include_geometry=True)
    expected = _snapshot(fixture, "nodes")
    assert await _graph(memgraph) == expected["graph"]
    assert await _records(backend, tmp_path) == expected["records"]


@pytest.mark.parametrize("fixture", FIXTURES)
async def test_the_rich_form_holds_nested_lists_and_reads_back_as_the_records_of_today(
    memgraph: Any, fixture: str, tmp_path: Path
) -> None:
    backend = MemgraphBackend(memgraph, rich=True)
    await import_file(backend, FIXTURES_DIR / f"{fixture}.ifc", MODEL, include_geometry=True)
    expected = _snapshot(fixture, "nodes")
    assert await _records(backend, tmp_path) == expected["records"], "the records are the same, byte for byte"
    seen = await _graph(memgraph)
    model = seen["nodes"][f"Model {MODEL}"]["properties"]
    assert model["form_version"] == RICH_FORM_VERSION != FORM_VERSION
    model["form_version"] = FORM_VERSION
    nested = sum(
        isinstance(value, list) and bool(value) and all(isinstance(item, list) for item in value)
        for node in seen["nodes"].values()
        for value in node["properties"].values()
    )
    as_neo4j = {key: {**node, "properties": neo4j_form(node["properties"])} for key, node in seen["nodes"].items()}
    assert as_neo4j == expected["graph"]["nodes"], "only the nested lists differ from today's graph"
    assert seen["relationships"] == expected["graph"]["relationships"]
    if fixture == "styled_mesh":
        assert nested == 1
        rows = await memgraph.run(
            "MATCH (n:IfcTriangulatedFaceSet {model_id: $m}) RETURN n.CoordIndex[0][2] AS third", m=MODEL
        )
        assert rows == [{"third": 3}], "an item of a nested list, which only the rich form can give"


async def test_every_kind_of_value_comes_back_from_the_rich_form_as_from_todays(memgraph: Any, tmp_path: Path) -> None:
    source = tmp_path / "every.ifc"
    source.write_bytes(exchange(*EVERY_KIND_OF_VALUE, *RAW_BYTES, *COMMENTS_AND_LAYOUT))
    written = {}
    for rich in (False, True):
        await memgraph.run("MATCH (n) DETACH DELETE n")
        backend = MemgraphBackend(memgraph, rich=rich)
        await import_file(backend, source, MODEL, include_geometry=True)
        if rich:
            nodes = await memgraph.run("MATCH (n:Entity {model_id: $m}) RETURN properties(n) AS p", m=MODEL)
            native = [
                key
                for row in nodes
                for key, value in row["p"].items()
                if isinstance(value, dict)
                or (isinstance(value, list) and any(isinstance(item, list) for item in value))
            ]
            assert len(native) >= 5, native
            answer = await memgraph.run(
                "MATCH (v:Entity {id: $v}), (f:Entity {id: $f}) "
                "RETURN v.ListValues[2].t AS type, v.ListValues[2].v[0] AS value, f.CoordIndex[1][0] AS index",
                v=f"{MODEL}:32",
                f=f"{MODEL}:39",
            )
            assert answer == [{"type": "IFCREAL", "value": 1.5, "index": 3}]
        written[rich] = tmp_path / f"back-{rich}.ifc"
        await export_file(backend, MODEL, written[rich])
    comparison = compare_files(source, written[True])
    assert comparison.identical, comparison.checks
    assert written[True].read_bytes() == written[False].read_bytes(), "the same file from either form"
