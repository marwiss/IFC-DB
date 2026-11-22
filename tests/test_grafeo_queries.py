# This file was generated with the assistance of an AI coding tool.
"""The named queries on Grafeo, in GQL: every query and ``property_values`` for every fixture, in each of the three
forms, answer as the snapshots of Neo4j and Memgraph do. ``IFC_DB_TEST_GRAFEO=1`` starts it."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from ifc_db.files import convert_file
from ifc_db.importer import import_records
from ifc_db.queries import run_query
from tests.conftest import FIXTURES_DIR
from tests.test_snapshots import FIXTURES, FORMS, MODEL, SNAPSHOTS, _answers

pytestmark = pytest.mark.integration
pytest.importorskip("ifcopenshell", reason="IfcOpenShell is not installed")


def _texts(answers: dict[str, Any]) -> dict[str, str]:
    """Each answer as JSON text, so that 0 and 0.0 differ, as in the snapshots."""
    return {key: json.dumps(value, sort_keys=True) for key, value in answers.items()}


@pytest.mark.parametrize("form", list(FORMS))
@pytest.mark.parametrize("fixture", FIXTURES)
async def test_every_query_answers_as_the_snapshot(grafeo: Any, fixture: str, form: str, tmp_path: Path) -> None:
    records = tmp_path / "records.jsonl"
    await convert_file(FIXTURES_DIR / f"{fixture}.ifc", records, **FORMS[form])
    await import_records(grafeo, MODEL, records)
    seen = await _answers(grafeo)
    snapshot = json.loads((SNAPSHOTS / f"{fixture}-{form}.json").read_text(encoding="utf-8"))
    for part in ("queries", "property_values"):
        found, expected = _texts(seen[part]), _texts(snapshot[part])
        assert found.keys() == expected.keys(), part
        differ = {key: (found[key], expected[key]) for key in expected if found[key] != expected[key]}
        assert not differ, differ


async def test_a_model_that_is_not_there_or_not_done_has_no_rows(grafeo: Any, tmp_path: Path) -> None:
    records = tmp_path / "records.jsonl"
    await convert_file(FIXTURES_DIR / "three_walls_gtin.ifc", records)
    await import_records(grafeo, "walls", records)
    some = await run_query(grafeo, "walls", "elements", {"class": "IfcWall"}, max_rows=2)
    assert len(some["rows"]) == 2 and some["truncated"]
    await grafeo.delete_record("walls", keep=True)
    assert (await run_query(grafeo, "walls", "element-classes"))["rows"] == []
    assert (await run_query(grafeo, "no-such-model", "element-classes"))["rows"] == []
