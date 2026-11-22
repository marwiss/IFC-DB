# This file was generated with the assistance of an AI coding tool.
"""A model through a real graph database into an ``ifcopenshell.file``, without STEP text, and a change in the graph
reaching it."""

from __future__ import annotations

from typing import Any

import pytest

from ifc_db.backends import as_backend
from ifc_db.files import import_file
from ifc_db.ifcopenshell_file import register_task, run_task
from tests.conftest import FIXTURES_DIR
from tests.test_ifcopenshell_file import DUMP, differences, opened

pytestmark = pytest.mark.integration
pytest.importorskip("neo4j", reason="the neo4j extra is not installed")

MODEL = FIXTURES_DIR / "three_walls_gtin.ifc"
WALL = "1Xezbq735AdBO_4DerG66G"
register_task(DUMP)


async def test_ifcopenshell_gets_the_model_from_the_graph(graph: Any) -> None:
    await import_file(graph, MODEL, "walls")
    built = await run_task(as_backend(graph), "walls", DUMP)
    assert built["unheld"]["count"] == 0
    assert not differences(built["answer"], opened(MODEL)[0])


async def test_ifcopenshell_sees_a_change_in_the_graph(graph: Any) -> None:
    await import_file(graph, MODEL, "walls")
    await graph.run("MATCH (w:IfcWall {model_id: 'walls', GlobalId: $id}) SET w.Name = 'Renamed in the graph'", id=WALL)
    built = await run_task(graph, "walls", "ifc_db.ifcopenshell_file:psets", {"global_ids": [WALL]})
    assert built["answer"][WALL]["Reuse"]["GTIN"] == "3"
    dump = await run_task(graph, "walls", DUMP)
    walls = [entity for entity in dump["answer"]["instances"].values() if entity[1] == WALL]
    assert [wall[3] for wall in walls] == ["Renamed in the graph"]
