# This file was generated with the assistance of an AI coding tool.
"""Neo4j as the archive and Memgraph as the working copy (B-72, B-109): a model goes from one to the other and back
through its file, and every file written on the way is the same, byte for byte.

One database at a time, each in a container of its own: Neo4j holds every fixture in the skeleton form and writes the
files; Memgraph reads them with every instance a node, in the richer form, under the schema's constraints, answers
what only that form can and writes them again; and Neo4j reads those and writes them once more. The models share the
working copy, so its constraints are made where IFC2X3, IFC4 and IFC4X3 agree. Runs when ``IFC_DB_TEST_MEMGRAPH=1``.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from ifc_db.backends.memgraph import MemgraphBackend
from ifc_db.equivalence import compare_files
from ifc_db.files import convert_file, export_file, import_file
from ifc_db.importer import import_records
from ifc_db.lossless import ROWS
from ifc_db.schema import safe_identifier
from tests.conftest import FIXTURES_DIR, connected, database

pytestmark = pytest.mark.integration
pytest.importorskip("ifcopenshell", reason="IfcOpenShell is not installed")
pytest.importorskip("neo4j", reason="the neo4j extra is not installed")

from tests.test_lossless import COMMENTS_AND_LAYOUT, EVERY_KIND_OF_VALUE, RAW_BYTES, exchange  # noqa: E402

BROKEN = "every_kind_of_value"  # breaks the schema on purpose, so it goes last


async def test_interplay_a_model_goes_from_neo4j_to_memgraph_and_back_and_every_file_is_the_same(
    tmp_path: Path,
) -> None:
    if os.environ.get("IFC_DB_TEST_MEMGRAPH") != "1":
        pytest.skip("Memgraph is tried with IFC_DB_TEST_MEMGRAPH=1")
    sources = {path.stem: path for path in sorted(FIXTURES_DIR.glob("*.ifc"))}
    sources[BROKEN] = tmp_path / "every.ifc"
    sources[BROKEN].write_bytes(exchange(*EVERY_KIND_OF_VALUE, *RAW_BYTES, *COMMENTS_AND_LAYOUT))
    folder = {name: tmp_path / name for name in sources}
    for path in folder.values():
        path.mkdir()

    # 1-2. The archive: Neo4j in the skeleton form, and the file written from it.
    with database("neo4j", "interplay") as target:
        async with connected(target) as neo4j:
            for name, source in sources.items():
                await import_file(neo4j, source, name)
                await export_file(neo4j, name, folder[name] / "archived.ifc")
                assert compare_files(source, folder[name] / "archived.ifc").identical, name

    # 3-5. The working copy: Memgraph, every instance a node, in the richer form, under the constraints. The fixtures
    # go in together, and the constraints after them; the file that breaks the schema after those are taken away.
    asked: dict[str, int] = {}
    with database("memgraph", "interplay") as target:
        async with connected(target) as memgraph:
            working = MemgraphBackend(memgraph, rich=True)
            for group in ([name for name in sources if name != BROKEN], [BROKEN]):
                await working.drop_constraints()  # a file is loaded without them, and they are made after it
                for name in group:
                    await convert_file(
                        folder[name] / "archived.ifc", folder[name] / "nodes.jsonl", include_geometry=True
                    )
                    await import_records(working, name, folder[name] / "nodes.jsonl")
                report = await working.apply_constraints()
                assert len(report["schemas"]) == 3 and report["trigger"], "IFC2X3, IFC4 and IFC4X3 in one working copy"
                if group != [BROKEN]:
                    assert report["refused"] == [] and report["disagreed"] > 0, report
                for name in group:
                    lines = (folder[name] / "nodes.jsonl").read_text(encoding="utf-8").splitlines()
                    asked[name] = await _ask_into_the_nested_lists(memgraph, name, lines)
                    await export_file(working, name, folder[name] / "worked.ifc")
                    worked = (folder[name] / "worked.ifc").read_bytes()
                    assert worked == (folder[name] / "archived.ifc").read_bytes(), name
            await working.drop_constraints()
    assert asked["styled_mesh"] == 1 and asked[BROKEN] >= 2, asked

    # 6. Back into the archive, and out again.
    with database("neo4j", "interplay") as target:
        async with connected(target) as neo4j:
            for name in sources:
                await import_file(neo4j, folder[name] / "worked.ifc", name)
                await export_file(neo4j, name, folder[name] / "again.ifc")
                again = (folder[name] / "again.ifc").read_bytes()
                assert again == (folder[name] / "archived.ifc").read_bytes(), name


async def _ask_into_the_nested_lists(memgraph: object, model_id: str, lines: list[str]) -> int:
    """The last item of the last row of every nested list in the records, as only the richer form can give it: in
    Neo4j the list is JSON text. Returns how many were asked."""
    asked = 0
    for record in map(json.loads, lines):
        for key, value in record["props"].items() if record["t"] == "n" else ():
            if isinstance(value, dict) and ROWS in value:
                rows = value[ROWS]
                found = await memgraph.run(  # type: ignore[attr-defined]
                    f"MATCH (n:Entity {{id: $id}}) RETURN n.{safe_identifier(key)}[$row][$column] AS item",
                    id=f"{model_id}:{record['step']}",
                    row=len(rows) - 1,
                    column=len(rows[-1]) - 1,
                )
                assert found == [{"item": rows[-1][-1]}], (model_id, record["step"], key)
                asked += 1
    return asked
