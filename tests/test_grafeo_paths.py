# This file was generated with the assistance of an AI coding tool.
"""Paths and inverses through Grafeo's backend: the same answers as on Neo4j and Memgraph.

For every fixture in each of the three forms the path that names every instance, and what no GlobalId reaches, are
those of the snapshots, and each path leads back to its instance; a change finds what refers to a node and makes its
inverse relationships anew as it does on Neo4j. ``IFC_DB_TEST_GRAFEO=1`` starts Grafeo.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from ifc_db.editing import StillReferred, delete_nodes, referrers, refresh_inverses
from ifc_db.files import convert_file
from ifc_db.importer import import_records
from ifc_db.paths import resolve, unreachable
from tests.conftest import FIXTURES_DIR
from tests.test_snapshots import FIXTURES, FORMS, MODEL, SNAPSHOTS, _paths

pytestmark = pytest.mark.integration
pytest.importorskip("ifcopenshell", reason="IfcOpenShell is not installed")

COLUMN_A = "0Spatial00000000000011"
INVERSE = (
    "MATCH (t:Entity {model_id: $model})-[r]->(a:Entity) WHERE r.position IS NULL "
    "RETURN t.step_id AS t, type(r) AS type, a.step_id AS a ORDER BY t, type, a"
)


async def _load(grafeo: Any, fixture: str, model_id: str, tmp_path: Path, **options: Any) -> None:
    records = tmp_path / f"{model_id}.jsonl"
    await convert_file(FIXTURES_DIR / fixture, records, **options)
    await import_records(grafeo, model_id, records)


@pytest.mark.parametrize("form", list(FORMS))
@pytest.mark.parametrize("fixture", FIXTURES)
async def test_the_paths_and_what_no_global_id_reaches_are_the_snapshots(
    grafeo: Any, fixture: str, form: str, tmp_path: Path
) -> None:
    await _load(grafeo, f"{fixture}.ifc", MODEL, tmp_path, **FORMS[form])
    snapshot = json.loads((SNAPSHOTS / f"{fixture}-{form}.json").read_text(encoding="utf-8"))
    seen = await _paths(grafeo, [int(step) for step in snapshot["paths"]])
    assert seen == {"paths": snapshot["paths"], "unreachable": snapshot["unreachable"]}
    for step, named in snapshot["paths"].items():
        if named is not None:
            assert (await resolve(grafeo, MODEL, named["global_id"], named["path"]))["step"] == int(step), named


async def test_what_refers_to_a_node_and_a_node_deleted_only_when_nothing_else_does(
    grafeo: Any, tmp_path: Path
) -> None:
    await _load(grafeo, "spatial.ifc", "m", tmp_path)
    assert await referrers(grafeo, "m", 31) == [
        {"step": 30, "ifc_class": "IfcWall", "attribute": "ObjectPlacement", "position": 0},
        {"step": 62, "ifc_class": "IfcLocalPlacement", "attribute": "PlacementRelTo", "position": 0},
    ]
    await _load(grafeo, "styled_mesh.ifc", "mesh", tmp_path)
    assert await referrers(grafeo, "mesh", 43) == [{"step": 45, "in_block": True}], "a circle in a block"
    with pytest.raises(StillReferred) as raised:
        await delete_nodes(grafeo, "mesh", [41])
    assert raised.value.referrers == [
        {"step": 42, "ifc_class": "IfcLocalPlacement", "position": 0, "target": 41, "attribute": "RelativePlacement"}
    ]
    with pytest.raises(StillReferred):
        await delete_nodes(grafeo, "mesh", [43])
    with pytest.raises(ValueError, match="no node #40"):
        await delete_nodes(grafeo, "mesh", [40])
    assert [r["step"] for r in await unreachable(grafeo, "mesh")] == [41, 42], "nothing went"
    assert await delete_nodes(grafeo, "mesh", [41, 42]) == 2, "together, as nothing else refers to them"
    assert await unreachable(grafeo, "mesh") == []
    assert (await grafeo.counts("m"))["entities"] > 0, "the other model is as it was"


async def test_inverses_made_anew_are_those_of_the_import_and_follow_a_change(grafeo: Any, tmp_path: Path) -> None:
    await _load(grafeo, "spatial.ifc", "m", tmp_path, include_geometry=True)
    before = await grafeo.run(INVERSE, model="m")
    counts = await refresh_inverses(grafeo, "m", await grafeo.steps("m"))
    assert counts == {"removed": len(before), "created": len(before)} and len(before) > 0
    assert await grafeo.run(INVERSE, model="m") == before

    await grafeo.run(
        "MATCH (:Entity {id: $v})-[r:RELATING_BUILDING_ELEMENT]->(:Entity {id: $wall}) DELETE r", v="m:69", wall="m:30"
    )
    await grafeo.run(
        "MATCH (v:Entity {id: $v}), (c:Entity {id: $column}) "
        "INSERT (v)-[:RELATING_BUILDING_ELEMENT {position: $position}]->(c)",
        v="m:69",
        column="m:50",
        position=0,
    )
    assert await refresh_inverses(grafeo, "m", [69]) == {"removed": 2, "created": 2}
    opening = await resolve(grafeo, "m", COLUMN_A, "HasOpenings[0].RelatedOpeningElement")
    assert opening["step"] == 61, "the column has the opening now"
    rows = await grafeo.run("MATCH (:Entity {id: $wall})-[r:HAS_OPENINGS]->() RETURN count(r) AS n", wall="m:30")
    assert rows == [{"n": 0}], "and the wall has it no longer"
