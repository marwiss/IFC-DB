# This file was generated with the assistance of an AI coding tool.
"""The spatial layer on Grafeo: the boxes and meshes as lists of numbers, the same pairs as on Neo4j and Memgraph
(``tests/test_spatial_round_trip.py``), the same facts on the model, and the same file back.

``IFC_DB_TEST_GRAFEO=1`` starts it. The geometry's pass runs IfcOpenShell in its worker, on the small fixture only.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from ifc_db.equivalence import compare_files
from ifc_db.exporter import export_records
from ifc_db.files import convert_file, write_file
from ifc_db.importer import import_records, model_facts
from ifc_db.spatial import (
    SpatialError,
    _read,
    add_spatial,
    import_spatial,
    overlapping_boxes,
    spatial_file,
    world_points,
)
from tests.conftest import FIXTURES_DIR, needs_grafeo

pytestmark = pytest.mark.integration
pytest.importorskip("ifcopenshell", reason="IfcOpenShell is not installed")

SPATIAL = FIXTURES_DIR / "spatial.ifc"
COUNTS = {"products": 7, "meshes": 6, "failed": 1}
BOX = ("bbox_min", "bbox_max", "bbox_centre")


@pytest.fixture(scope="module")
def geometry(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path]:
    """The geometry's records of the fixture, from one pass in the worker."""
    needs_grafeo()
    out = tmp_path_factory.mktemp("geometry") / "geometry.jsonl"
    asyncio.run(spatial_file(SPATIAL, out, threads=2))
    yield out


async def _load(grafeo: Any, model_id: str, tmp_path: Path, source: Path = SPATIAL) -> None:
    records = tmp_path / f"{model_id}.jsonl"
    await convert_file(source, records)
    await import_records(grafeo, model_id, records)


async def _written(grafeo: Any, model_id: str, tmp_path: Path) -> Path:
    out, back = tmp_path / "out.jsonl", tmp_path / "back.ifc"
    await export_records(grafeo, model_id, out)
    await write_file(out, back)
    return back


async def test_the_boxes_are_lists_of_the_records_numbers_and_the_file_stays_the_same(
    grafeo: Any, geometry: Path, tmp_path: Path
) -> None:
    await _load(grafeo, "spatial", tmp_path)
    assert await add_spatial(grafeo, SPATIAL, "spatial") == COUNTS
    header, products, _failures, _end, _meshes = _read(geometry)
    boxes = await grafeo.run(
        "MATCH (n:Entity {model_id: $m}) WHERE n.bbox_centre IS NOT NULL "
        "RETURN n.step_id AS step, n.bbox_min AS bbox_min, n.bbox_max AS bbox_max, n.bbox_centre AS bbox_centre "
        "ORDER BY step",
        m="spatial",
    )
    assert boxes == sorted(
        ({"step": p["step"], **{key: p[key] for key in BOX}} for p in products), key=lambda row: row["step"]
    ), "every number as the records have it"
    inside = await grafeo.run(
        "MATCH (n:Entity {model_id: $m}) WHERE n.bbox_centre[0] >= $low[0] AND n.bbox_centre[0] <= $high[0] "
        "AND n.bbox_centre[1] >= $low[1] AND n.bbox_centre[1] <= $high[1] "
        "AND n.bbox_centre[2] >= $low[2] AND n.bbox_centre[2] <= $high[2] RETURN n.Name AS name ORDER BY name",
        m="spatial",
        low=[5.0, -1.0, 0.0],
        high=[9.0, 1.0, 3.0],
    )
    assert inside == [{"name": "Column A"}, {"name": "Column B"}], "what has its centre in a box"
    facts = await model_facts(grafeo, "spatial")
    assert facts is not None
    spatial = {key: value for key, value in facts.items() if key.startswith("spatial_")}
    assert isinstance(spatial.pop("spatial_at"), str)
    assert spatial == {
        "spatial_failed": 1,
        "spatial_ifcopenshell": header["ifcopenshell"],
        "spatial_meshes": False,
        "spatial_products": 7,
    }

    assert compare_files(SPATIAL, await _written(grafeo, "spatial", tmp_path)).identical, "only the attributes"
    assert await import_spatial(grafeo, "spatial", geometry) == COUNTS
    counted = await grafeo.run(
        "MATCH (n:Entity {model_id: $m}) WHERE n.bbox_centre IS NOT NULL RETURN count(n) AS n", m="spatial"
    )
    assert counted == [{"n": 7}], "worked out again, in place of the boxes from before"


async def test_boxes_from_another_file_change_nothing(grafeo: Any, geometry: Path, tmp_path: Path) -> None:
    await _load(grafeo, "walls", tmp_path, FIXTURES_DIR / "three_walls_gtin.ifc")
    with pytest.raises(SpatialError, match="7 of the 7 products are not in the model"):
        await import_spatial(grafeo, "walls", geometry)
    rows = await grafeo.run(
        "MATCH (n:Entity {model_id: $m}) WHERE n.bbox_centre IS NOT NULL RETURN count(n) AS n", m="walls"
    )
    assert rows == [{"n": 0}]
    with pytest.raises(SpatialError, match="no such model"):
        await import_spatial(grafeo, "nowhere", geometry)


async def test_the_pairs_are_those_of_neo4j_in_the_same_order(grafeo: Any, geometry: Path, tmp_path: Path) -> None:
    for model in ("spatial", "again"):
        await _load(grafeo, model, tmp_path)
        await import_spatial(grafeo, model, geometry)
    boxes = await grafeo.run(
        "MATCH (n:Entity {model_id: $m}) WHERE n.bbox_centre IS NOT NULL "
        "RETURN n.step_id AS step, n.bbox_min AS low, n.bbox_max AS high",
        m="spatial",
    )

    def by_hand(clearance: float) -> list[tuple[int, int]]:
        return sorted(
            (a["step"], b["step"])
            for a in boxes
            for b in boxes
            if a["step"] < b["step"]
            and all(
                a["low"][i] <= b["high"][i] + clearance and b["low"][i] <= a["high"][i] + clearance for i in range(3)
            )
        )

    pairs = await overlapping_boxes(grafeo, "spatial")
    assert [(p["step"], p["other_step"]) for p in pairs] == [(30, 61), (30, 70), (61, 70)] == by_hand(0.0)
    assert pairs[1] == {
        "step": 30,
        "global_id": "0Spatial00000000000010",
        "ifc_class": "IfcWall",
        "other_step": 70,
        "other_global_id": "0Spatial00000000000015",
        "other_ifc_class": "IfcDoor",
    }
    near = await overlapping_boxes(grafeo, "spatial", clearance=2.0)
    assert [(p["step"], p["other_step"]) for p in near] == by_hand(2.0) and len(near) > 3
    without = await overlapping_boxes(grafeo, "spatial", exclude=("IfcOpeningElement",))
    assert [(p["step"], p["other_step"]) for p in without] == [(30, 70)]
    between = await overlapping_boxes(grafeo, "spatial", "again")
    assert len(between) == 7 + 2 * 3, "each product with its copy, and each pair both ways"
    assert [(p["step"], p["other_step"]) for p in between] == sorted((p["step"], p["other_step"]) for p in between)
    assert await overlapping_boxes(grafeo, "spatial", "nowhere") == []


async def test_the_meshes_are_lists_of_corners_in_project_coordinates(
    grafeo: Any, geometry: Path, tmp_path: Path
) -> None:
    await _load(grafeo, "spatial", tmp_path)
    await import_spatial(grafeo, "spatial", geometry, meshes=True)
    _header, products, _failures, _end, meshes = _read(geometry, with_meshes=True)
    rows = await grafeo.run(
        "MATCH (n:Entity {model_id: $m}) WHERE n.mesh_faces IS NOT NULL "
        "RETURN n.step_id AS step, n.mesh_points AS points, n.mesh_faces AS faces",
        m="spatial",
    )
    found = {row["step"]: (row["points"], row["faces"]) for row in rows}
    assert found == {
        p["step"]: (world_points(meshes[p["mesh"]][0], p["matrix"]), meshes[p["mesh"]][1]) for p in products
    }, "every corner as a list [x, y, z], and the triangles"
    tall = await grafeo.run(
        "MATCH (n:Entity {model_id: $m}) FOR p IN n.mesh_points FILTER p[2] > $z "
        "RETURN DISTINCT n.Name AS name ORDER BY name",
        m="spatial",
        z=2.9,
    )
    assert tall == [{"name": "Column A"}, {"name": "Column B"}, {"name": "Wall"}], "what reaches above 2.9 m"
    facts = await model_facts(grafeo, "spatial")
    assert facts is not None and facts["spatial_meshes"] is True
    assert compare_files(SPATIAL, await _written(grafeo, "spatial", tmp_path)).identical, "only the attributes"
    await import_spatial(grafeo, "spatial", geometry)
    rows = await grafeo.run(
        "MATCH (n:Entity {model_id: $m}) WHERE n.mesh_faces IS NOT NULL RETURN count(n) AS n", m="spatial"
    )
    assert rows == [{"n": 0}], "a pass without them takes them away"
