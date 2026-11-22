# This file was generated with the assistance of an AI coding tool.
"""PostgreSQL's backend: every fixture in, the same file out, and the records Neo4j gives, in each of the three forms.

The core loads and exports through the backend, so what is tried here is the backend's SQL and its tables. Each load is
counted after, as on Grafeo. ``IFC_DB_TEST_POSTGRES=1`` starts it.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import pytest

from ifc_db.equivalence import compare_files
from ifc_db.exporter import NotExportable, export_records
from ifc_db.files import convert_file, write_file
from ifc_db.importer import MODEL_FACTS, delete_model, import_records, model_facts, models
from ifc_db.records import Block, NewEntity, Reference
from ifc_db.step import StepFile
from tests.conftest import FIXTURES_DIR
from tests.test_grafeo import EMPTY, WALLS, _held
from tests.test_snapshots import FIXTURES, FORMS, MODEL, SNAPSHOTS, _record

pytestmark = pytest.mark.integration
pytest.importorskip("ifcopenshell", reason="IfcOpenShell is not installed")
psycopg = pytest.importorskip("psycopg", reason="the postgresql extra is not installed")


@pytest.mark.parametrize("form", list(FORMS))
@pytest.mark.parametrize("fixture", FIXTURES)
async def test_a_file_comes_back_identical_with_the_records_neo4j_gives(
    postgres: Any, fixture: str, form: str, tmp_path: Path
) -> None:
    source = FIXTURES_DIR / f"{fixture}.ifc"
    records, out, target = tmp_path / "records.jsonl", tmp_path / "out.jsonl", tmp_path / "back.ifc"
    await convert_file(source, records, **FORMS[form])
    loaded = await import_records(postgres, MODEL, records)
    assert await postgres.counts(MODEL) == _held(records, loaded)
    written = await export_records(postgres, MODEL, out)
    assert written == len(StepFile(source.read_bytes())), "every instance, the rows' and the blocks'"
    snapshot = json.loads((SNAPSHOTS / f"{fixture}-{form}.json").read_text(encoding="utf-8"))
    assert [_record(line) for line in out.read_text(encoding="utf-8").splitlines()] == snapshot["records"]
    await write_file(out, target)
    comparison = compare_files(source, target)
    assert comparison.identical, comparison


async def test_rows_of_points_are_lists_and_every_number_comes_back(postgres: Any, tmp_path: Path) -> None:
    source, records = tmp_path / "points.ifc", tmp_path / "records.jsonl"
    source.write_bytes(
        b"ISO-10303-21;\nHEADER;\nFILE_DESCRIPTION(('ViewDefinition [x]'),'2;1');\n"
        b"FILE_NAME('p.ifc','2026-11-10T00:00:00',(''),(''),'','',$);\nFILE_SCHEMA(('IFC4'));\nENDSEC;\nDATA;\n"
        b"#1=IFCCARTESIANPOINTLIST3D(((0.,-0.,5.E-324),(1.7976931348623157E+308,-2.5,1.E-07),(1.,2.,3.)));\n"
        b"#2=IFCCARTESIANPOINTLIST2D(((0.,1.),(2.,3.)));\n"
        b"#3=IFCTRIANGULATEDFACESET(#1,$,$,((1,2,3)),$);\nENDSEC;\nEND-ISO-10303-21;\n"
    )
    await convert_file(source, records, include_geometry=True)
    loaded = await import_records(postgres, "points", records)
    assert await postgres.counts("points") == _held(records, loaded)
    rows = await postgres.run(
        "SELECT step, props -> 'CoordList' AS rows FROM ifc_db.entity WHERE model_id = %s AND labels @> %s::text[] "
        "ORDER BY step",
        ("points", ["IfcCartesianPointList"]),
    )
    assert [row["rows"] for row in rows] == [
        [[0.0, -0.0, 5e-324], [1.7976931348623157e308, -2.5, 1e-07], [1.0, 2.0, 3.0]],
        [[0.0, 1.0], [2.0, 3.0]],
    ]
    assert math.copysign(1.0, rows[0]["rows"][0][1]) == -1.0, "the sign of a zero"
    out, target = tmp_path / "out.jsonl", tmp_path / "back.ifc"
    await export_records(postgres, "points", out)
    await write_file(out, target)
    assert compare_files(source, target).identical


async def test_the_models_record_and_taking_a_model_out(postgres: Any, tmp_path: Path) -> None:
    records = tmp_path / "records.jsonl"
    await convert_file(WALLS, records)
    facts = await import_records(postgres, "own", records)
    found = await model_facts(postgres, "own")
    assert found is not None and found["whole"] and found["id"] == "own"
    assert {key: found[key] for key in MODEL_FACTS} == {key: facts[key] for key in MODEL_FACTS}
    project = await postgres.run("SELECT project FROM ifc_db.model WHERE id = %s", ("own",))
    assert project == [{"project": 91}], "the record knows its IfcProject, #91 in the fixture"
    await postgres.set_facts("own", {"project_id": "p", "spatial_note": "x"})
    await postgres.set_facts("own", {"spatial_note": None})
    record = await postgres.model("own")
    assert record is not None and record["project_id"] == "p" and "spatial_note" not in record, "None takes a fact away"
    await import_records(postgres, "other", records)
    await postgres.start_import("Zed", 2)
    expected = [{"id": "Zed", "whole": False}, {"id": "other", "whole": True}, {"id": "own", "whole": True}]
    assert await models(postgres) == expected, "in the order of the characters, whatever the collation"
    await delete_model(postgres, "Zed")
    held = await postgres.counts("other")
    assert held["blocks"] > 0 and held == await postgres.counts("own")

    assert await delete_model(postgres, "own", keep_model=True) == facts["entities"]
    emptied = await model_facts(postgres, "own")
    assert emptied is not None and not emptied["whole"] and "imported_at" not in emptied
    assert await postgres.counts("own") == EMPTY
    with pytest.raises(NotExportable, match="not done"):
        await export_records(postgres, "own", tmp_path / "never.jsonl")
    await delete_model(postgres, "own")
    assert await model_facts(postgres, "own") is None
    assert await models(postgres) == [{"id": "other", "whole": True}]
    assert await postgres.counts("other") == held, "the other model is as it was"
    out, target = tmp_path / "out.jsonl", tmp_path / "back.ifc"
    await export_records(postgres, "other", out)
    await write_file(out, target)
    assert compare_files(WALLS, target).identical


async def test_a_fact_comes_back_as_it_went_in(postgres: Any) -> None:
    await postgres.start_import("m", 2)
    odd = {"nul": "a\x00b", "half": "\ud800", "zero": -0.0, "big": 2**70, "nested": [[1, 2.5], {"k": None}]}
    await postgres.set_facts("m", odd)
    record = await postgres.model("m")
    assert record is not None and {key: record[key] for key in odd} == odd
    assert math.copysign(1.0, record["zero"]) == -1.0
    with pytest.raises(ValueError, match="JSON compliant"):
        await postgres.set_facts("m", {"nan": math.nan})


async def test_the_tables_refuse_what_is_not_there_or_there_twice(postgres: Any) -> None:
    await postgres.ensure_schema()
    await postgres.add_entities("m", [NewEntity(1, ("IfcWall",), {"Name": "one"}, {})])
    with pytest.raises(psycopg.errors.UniqueViolation):
        await postgres.add_entities("m", [NewEntity(1, ("IfcSlab",), {"Name": "two"}, {})])
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        await postgres.add_references("m", [Reference(1, "RELATING", 2, 0)])
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        await postgres.add_blocks("m", [Block(5, 1, "eJw=")])
    with pytest.raises(ValueError, match="position"):
        await postgres.add_references("m", [Reference(1, "RELATING", 1, [0])])
    with pytest.raises(ValueError, match="unsafe identifier"):
        await postgres.add_entities("m", [NewEntity(2, ("Ifc Wall",), {}, {})])
    assert await postgres.counts("m") == {**EMPTY, "entities": 1}
