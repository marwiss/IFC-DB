# This file was generated with the assistance of an AI coding tool.
"""Memgraph's own backend: today's graph by default, the richer form, which reads back as Neo4j's form, and the strict
mode.

These run on a Memgraph of their own, for this module alone, when ``IFC_DB_TEST_MEMGRAPH=1``, so that no constraint or
trigger is left behind for the other tests.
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
from tests.test_snapshots import SNAPSHOTS, _graph, _paths, _record  # noqa: E402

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
        try:
            yield graph
        finally:
            await MemgraphBackend(graph).drop_constraints()


async def _refused(graph: Any, statement: str, **params: Any) -> str | None:
    """Why Memgraph refused a change, or None when it made it. In a transaction of its own, so that the driver does not
    try again: a trigger's refusal is a transient error, which a managed transaction tries for half a minute."""
    try:
        async with graph.driver.session() as session:
            await (await session.run(statement, **params)).consume()
    except Exception as exc:  # the refusal is what is looked for
        return str(exc)
    return None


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


# The strict mode


async def test_the_constraints_refuse_a_wrong_change_after_the_load_and_let_a_right_one_through(memgraph: Any) -> None:
    backend = MemgraphBackend(memgraph, rich=True)
    await import_file(backend, FIXTURES_DIR / "storey_placement.ifc", MODEL, include_geometry=True)
    report = await backend.apply_constraints(enums=True)
    assert report["schemas"] == ["IFC4X3_ADD2"] and report["refused"] == [], report["refused"]
    assert (report["typed"], report["exists"], report["unique"], report["trigger"]) == (1142, 443, 1, True)
    assert report["enums"] == 243 and report["disagreed"] == 0
    storey, other = f"{MODEL}:40", "0Storey000000000000005"
    move = (
        "MATCH (n:Entity {id: $id})-[r:OBJECT_PLACEMENT]->(), (t:Entity {id: $to}) "
        "DELETE r CREATE (n)-[:OBJECT_PLACEMENT {position: 0}]->(t)"
    )
    enum = "MATCH (n:Entity {id: $id}) SET n.CompositionType = ToEnum('IfcElementCompositionEnum', $word)"
    wrong = {
        "IS TYPED FLOAT": ("MATCH (n:Entity {id: $id}) SET n.Elevation = 'high'", {}),
        "existence constraint": ("MATCH (n:Entity {id: $id}) REMOVE n.GlobalId", {}),
        "unique constraint": ("MATCH (n:Entity {id: $id}) SET n.GlobalId = $other", {"other": other}),
        "ifc_db_references": (move, {"to": f"{MODEL}:4"}),  # a point, which is no placement
        "IS TYPED ENUM": ("MATCH (n:Entity {id: $id}) SET n.CompositionType = 'ELEMENT'", {}),
        "BANANA": (enum, {"word": "BANANA"}),
    }
    for why, (statement, params) in wrong.items():
        refusal = await _refused(memgraph, statement, id=storey, **params)
        assert refusal is not None and why in refusal, (why, refusal)
    right = [
        ("MATCH (n:Entity {id: $id}) SET n.Elevation = 2.5", {}),
        (enum, {"word": "PARTIAL"}),
        (move, {"to": f"{MODEL}:51"}),
    ]
    for statement, params in right:
        assert await _refused(memgraph, statement, id=storey, **params) is None, statement
    assert await backend.drop_constraints() == 1142 + 443 + 1
    assert await _refused(memgraph, "MATCH (n:Entity {id: $id}) SET n.Elevation = 'high'", id=storey) is None
    rows = await memgraph.run("MATCH (n:Entity {id: $id}) RETURN n.CompositionType AS kind", id=storey)
    assert rows == [{"kind": "PARTIAL"}], "an ENUM value is its word again"


BROKEN = (
    "#1=IFCPROJECT('0000000000000000000001',$,'p',$,$,$,$,$,$);",
    "#2=IFCBUILDINGSTOREY('0000000000000000000002',$,'s',$,$,#3,$,$,.ELEMENT.,'high');",
    "#3=IFCLOCALPLACEMENT($,#4);",
    "#4=IFCAXIS2PLACEMENT3D(#5,$,$);",
    "#5=IFCCARTESIANPOINT((0.,0.,0.));",
    "#6=IFCWALL($,$,'w',$,$,$,$,$,$);",
    "#7=IFCBUILDINGSTOREY('0000000000000000000007',$,'t',$,$,#3,$,$,.ELEMENT.,3.);",
)


async def test_a_file_that_breaks_the_schema_loads_and_what_it_broke_is_in_the_answer(
    memgraph: Any, tmp_path: Path
) -> None:
    source = tmp_path / "broken.ifc"
    source.write_bytes(exchange(*BROKEN))
    backend = MemgraphBackend(memgraph, rich=True)
    await import_file(backend, source, MODEL, include_geometry=True)
    report = await backend.apply_constraints()
    refused = {entry["constraint"] for entry in report["refused"]}
    assert refused == {
        "CREATE CONSTRAINT ON (n:IfcBuildingStorey) ASSERT n.Elevation IS TYPED FLOAT",  # 'high'
        "CREATE CONSTRAINT ON (n:IfcRoot) ASSERT EXISTS (n.GlobalId)",  # the wall has none
    }, report["refused"]
    assert report["unique"] == 1 and report["trigger"] and report["typed"] == 1026 - 1
    storey = f"{MODEL}:7"
    named = await _refused(memgraph, "MATCH (n:Entity {id: $id}) SET n.Name = 1", id=storey)
    assert "IS TYPED STRING" in (named or "")
    duplicate = await _refused(
        memgraph, "MATCH (n:Entity {id: $id}) SET n.GlobalId = '0000000000000000000002'", id=storey
    )
    assert "unique constraint" in (duplicate or "")
    back = tmp_path / "back.ifc"
    await export_file(backend, MODEL, back)
    assert compare_files(source, back).identical, "the file that broke the schema comes back as it was"
    elevation = await _refused(memgraph, "MATCH (n:Entity {id: $id}) SET n.Elevation = 'low'", id=storey)
    assert elevation is None, "what the file broke has no constraint to hold it, and is left to the library's check"


async def test_constraints_are_made_where_the_schemas_in_the_database_agree(memgraph: Any) -> None:
    backend = MemgraphBackend(memgraph)
    await import_file(backend, FIXTURES_DIR / "three_walls_gtin.ifc", "ifc2x3", include_geometry=True)
    await import_file(backend, FIXTURES_DIR / "spatial.ifc", "ifc4", include_geometry=True)
    report = await backend.apply_constraints()
    assert report["schemas"] == ["IFC2X3", "IFC4"] and report["refused"] == [], report["refused"]
    assert (report["typed"], report["exists"], report["disagreed"]) == (1273, 441, 106)
    wall = await memgraph.run("MATCH (n:IfcWall {model_id: 'ifc2x3'}) RETURN n.id AS id LIMIT 1")
    named = await _refused(memgraph, "MATCH (n:Entity {id: $id}) SET n.Name = 1", id=wall[0]["id"])
    assert "IS TYPED STRING" in (named or "")


# Paths and inverses


@pytest.mark.parametrize("fixture", FIXTURES)
async def test_the_rich_form_gives_the_paths_of_today(memgraph: Any, fixture: str) -> None:
    backend = MemgraphBackend(memgraph, rich=True)
    await import_file(backend, FIXTURES_DIR / f"{fixture}.ifc", MODEL, include_geometry=True)
    expected = _snapshot(fixture, "nodes")
    seen = await _paths(backend, [int(step) for step in expected["paths"]])
    assert seen == {"paths": expected["paths"], "unreachable": expected["unreachable"]}, "inverse sets ordered as today"
