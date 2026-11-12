# This file was generated with the assistance of an AI coding tool.
"""A model from the records of a lossless conversion as an ``ifcopenshell.file``, without STEP text and without a
database, compared with IfcOpenShell's own reading of the file. Skipped without IfcOpenShell."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from tests.conftest import FIXTURES_DIR

pytest.importorskip("ifcopenshell", reason="the ifc-db extra is not installed")

from ifc_db.convert import write_jsonl
from ifc_db.files import ConversionFailed
from ifc_db.ifcopenshell_file import register_task, run_task_on_records
from ifc_db.lossless import NATIVE
from tests.test_lossless import as_the_graph_holds_them, exchange

DUMP = "tests.ifcopenshell_dump:dump"
FIXTURES = sorted(FIXTURES_DIR.glob("*.ifc"))
MODEL = FIXTURES_DIR / "three_walls_gtin.ifc"
WALL = "1Xezbq735AdBO_4DerG66G"
register_task(DUMP)


def records_of(source: Path, tmp_path: Path, **options: Any) -> Path:
    """The records of a lossless conversion in the form an export reads them out of the graph."""
    raw = tmp_path / f"{source.stem}.raw.jsonl"
    write_jsonl(source, raw, lossless=True, **options)
    with raw.open(encoding="utf-8") as lines:
        records = [json.loads(line) for line in lines]
    return as_the_graph_holds_them(records, tmp_path / f"{source.stem}.jsonl")


def opened(*sources: Path) -> list[dict[str, Any]]:
    """What ``ifcopenshell.open`` makes of each file, in a process of its own."""
    command = [sys.executable, "-m", "tests.ifcopenshell_dump", *map(str, sources)]
    answer = subprocess.run(command, capture_output=True, timeout=300, check=True, encoding="utf-8")  # noqa: S603 - this very interpreter
    return json.loads(answer.stdout.strip().splitlines()[-1])


@pytest.fixture(scope="module")
def by_ifcopenshell() -> dict[str, dict[str, Any]]:
    return dict(zip((path.name for path in FIXTURES), opened(*FIXTURES), strict=True))


def differences(ours: dict[str, Any], theirs: dict[str, Any]) -> list[str]:
    found = [f"header {name}" for name in ours["header"] if ours["header"][name] != theirs["header"][name]]
    ids = ours["instances"].keys() | theirs["instances"].keys()
    return found + [f"#{i}" for i in sorted(ids, key=int) if ours["instances"].get(i) != theirs["instances"].get(i)]


@pytest.mark.parametrize("source", FIXTURES, ids=lambda path: path.stem)
async def test_a_model_is_what_ifcopenshell_reads_from_the_file(
    source: Path, tmp_path: Path, by_ifcopenshell: dict[str, dict[str, Any]]
) -> None:
    built = await run_task_on_records(records_of(source, tmp_path), DUMP)
    theirs = by_ifcopenshell[source.name]
    assert built["unheld"] == {"count": 0, "kinds": {}, "places": []}
    assert built["instances"] == len(theirs["instances"])
    assert not differences(built["answer"], theirs)


async def test_instances_kept_as_nodes_are_the_same(tmp_path: Path, by_ifcopenshell: dict[str, Any]) -> None:
    built = await run_task_on_records(records_of(MODEL, tmp_path, include_geometry=True), DUMP)
    assert built["unheld"]["count"] == 0
    assert not differences(built["answer"], by_ifcopenshell[MODEL.name])


# What IfcOpenShell cannot hold, with what it can next to it.
VALUES = {
    1: ("IFCWALL('0000000000000000000016',$,$,$,$,$,$,$,.NULLENUM.)", "PredefinedType", "a value IfcOpenShell refuses"),
    2: ("IFCMATERIALPROPERTIES('n',$,($,$),$)", "Properties", "$ in a list"),
    3: ("IFCBLOBTEXTURE(.T.,.F.,$,$,$,'png',\"15\")", None, None),
    4: ("IFCMATERIAL('a\\X\\00b',$,$)", "Name", "a value IfcOpenShell holds otherwise"),
    5: ("IFCCARTESIANPOINT((1,2.,3.))", "Coordinates", "a value IfcOpenShell holds otherwise"),
    6: ("IFCCARTESIANPOINT((1.E+999,0.,0.))", "Coordinates", "a value IfcOpenShell refuses"),
    7: ("IFCMATERIAL('\\X2\\D83D\\X0\\',$,$)", "Name", "a value IfcOpenShell refuses"),
    8: ("IFCSIUNIT($,.LENGTHUNIT.,$,.METRE.)", "Dimensions", "$ where the schema derives the value"),
    9: ("IFCMATERIAL(*,$,$)", "Name", "* where the schema derives nothing"),
    10: ("IFCNOSUCHTHING(1)", None, "an instance of a class the schema does not have"),
    11: ("IFCMATERIAL('a',$)", None, "an instance with another number of attributes than its class"),
    12: ("IFCMATERIALLAYER(#99,1.,$,$,$,$,$)", "Material", "a reference to an instance the model does not have"),
    13: ("(IFCA(1)IFCB(2))", None, "a complex instance"),
    14: (b"IFCMATERIAL('\xc4',$,$)", "Name", "a string with bytes above 0x7F"),
    2**31: ("IFCMATERIAL('far',$,$)", None, "an id above 2**31 - 1"),
    15: ("IFCPROPERTYSINGLEVALUE('u',$,IFCLOGICAL(.U.),$)", None, None),
    16: ("IFCPROPERTYSINGLEVALUE('b',$,IFCBOOLEAN(.F.),$)", None, None),
    17: ("IFCCARTESIANPOINT((-0.,5.E-324,1.7976931348623157E+308))", None, None),
    18: ("IFCBLOBTEXTURE(.T.,.F.,$,$,$,'png',\"0\")", None, None),
}


async def test_what_ifcopenshell_cannot_hold_is_said_and_the_rest_is_held(tmp_path: Path) -> None:
    source = tmp_path / "values.ifc"
    statements = [
        b"#%d=%s;" % (step, text if isinstance(text, bytes) else text.encode()) for step, (text, *_) in VALUES.items()
    ]
    source.write_bytes(exchange(*statements))
    built = await run_task_on_records(records_of(source, tmp_path), DUMP)
    unheld = built["unheld"]
    expected = {(step, attribute, kind) for step, (_text, attribute, kind) in VALUES.items() if kind}
    assert {(place["step"], place["attribute"], place["kind"]) for place in unheld["places"]} == expected
    assert unheld["count"] == len(expected) == sum(unheld["kinds"].values())
    instances = built["answer"]["instances"]
    assert instances["3"][-1] == "101", "a binary value is its bits, which ifcopenshell.file.from_string gets wrong"
    assert instances["18"][-1] == ""
    assert instances["15"][3] == {"IfcLogical": "UNKNOWN"} and instances["16"][3] == {"IfcBoolean": False}
    assert instances["17"][1] == [
        {"r": "-0x0.0p+0"},
        {"r": "0x0.0000000000001p-1022"},
        {"r": "0x1.fffffffffffffp+1023"},
    ]
    assert instances["1"][-1] is None and instances["2"][3] is None, "what IfcOpenShell refuses is left out"
    assert instances["5"][1] == [
        {"r": "0x1.0000000000000p+0"},
        {"r": "0x1.0000000000000p+1"},
        {"r": "0x1.8000000000000p+1"},
    ]
    assert {"10", "13", str(2**31)}.isdisjoint(instances) and "12" in instances
    assert built["answer"]["header"]["file_name"][-1] is None


async def test_a_node_with_what_ifc_has_no_value_for_is_said(tmp_path: Path) -> None:
    records = records_of(FIXTURES_DIR / "site.ifc", tmp_path)
    lines = records.read_text(encoding="utf-8").splitlines()
    for number, line in enumerate(lines[1:], 1):
        record = json.loads(line)
        if record["step"] == 20:  # the IfcSite, given a date where its Name is, as a program might set one
            record["props"]["Name"] = {NATIVE: "datetime"}
            lines[number] = json.dumps(record)
    records.write_text("\n".join(lines) + "\n", encoding="utf-8")
    built = await run_task_on_records(records, DUMP)
    assert [(place["step"], place["kind"]) for place in built["unheld"]["places"]] == [
        (20, "an instance the graph cannot give back")
    ]
    assert built["answer"]["instances"]["20"] == ["IfcSite", *[None] * 14]


async def test_the_tasks_of_ifc_db_answer(tmp_path: Path) -> None:
    records = records_of(MODEL, tmp_path)
    psets = await run_task_on_records(records, "ifc_db.ifcopenshell_file:psets", {"global_ids": [WALL, "missing"]})
    assert psets["answer"]["missing"] is None
    assert psets["answer"][WALL]["Reuse"]["GTIN"] == "3"
    classes = await run_task_on_records(records, "ifc_db.ifcopenshell_file:classes")
    assert classes["answer"]["IfcWallStandardCase"] == 3 and sum(classes["answer"].values()) == classes["instances"]
    with pytest.raises(ConversionFailed, match="the task"):
        await run_task_on_records(records, "ifc_db.ifcopenshell_file:psets", ["not", "a", "mapping"])


@pytest.mark.parametrize("task", ["os:system", "ifc_db.files:import_file", "tests.ifcopenshell_dump:described"])
async def test_only_the_tasks_of_ifc_db_and_registered_ones_run(task: str, tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="no task of ifc_db"):
        await run_task_on_records(tmp_path / "never.jsonl", task)


def test_a_task_is_named_as_module_and_function() -> None:
    for name in ("os.system", "os:system()", "../x:y", "a b:c", ""):
        with pytest.raises(ValueError, match="module:function"):
            register_task(name)
