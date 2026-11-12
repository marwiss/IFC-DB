# This file was generated with the assistance of an AI coding tool.
"""Memgraph's richer form without a database: what is kept as it is, what stays text, and how it reads back."""

from __future__ import annotations

import json
from collections import Counter

import pytest

from ifc_db.backends.memgraph import (
    Constraint,
    agreed_enums,
    holds,
    neo4j_form,
    reference_trigger,
    rich_entity,
    schema_constraints,
)
from ifc_db.plan import plan_of
from ifc_db.records import NewEntity

ROWS = [[1, 2, 3], [3, 2, 1]]
TAGGED_LIST = json.dumps([{"t": "IFCLABEL", "v": ["p"]}, {"t": "IFCREAL", "v": [1.5]}])
STAYS = {
    "Large": json.dumps([{"d": 2**70}]),  # an integer beyond 64 bits
    "Nul": json.dumps(["a\x00b"]),  # NUL
    "Half": json.dumps(["\ud83d"]),  # half of a surrogate pair
    "Word": json.dumps("NOTDEFINED"),  # a string, which is no list or map
    "Spaced": '[{"v": [1.5], "t": "IFCREAL"}]',  # text that is not the JSON it would be written back as
}


def _entity() -> NewEntity:
    props: dict = {"ifc_class": "IfcTriangulatedFaceSet", "CoordIndex": json.dumps(ROWS), "Name": "a"}
    props |= {"ListValues": TAGGED_LIST, "ListValues__type": "$json", "ifc_args": json.dumps([1, None, {"r": 0}])}
    for key, text in STAYS.items():
        props |= {key: text, f"{key}__type": "$json"}
    return NewEntity(1, ("IfcTriangulatedFaceSet",), props, {}, {"CoordIndex": ROWS})


def test_nested_lists_and_the_lists_and_maps_of_tagged_json_are_kept_as_they_are() -> None:
    entity = _entity()
    rich = rich_entity(entity)
    assert rich.props["CoordIndex"] == ROWS
    assert rich.props["ListValues"] == json.loads(TAGGED_LIST)
    assert rich.props["ifc_args"] == [1, None, {"r": 0}], "a null in a list, which Memgraph keeps"
    assert {key: rich.props[key] for key in STAYS} == STAYS, "what Memgraph might not keep stays text"
    assert rich.props["Name"] == "a" and entity.props["CoordIndex"] == json.dumps(ROWS), "the entity is left as it was"


def test_what_is_read_back_is_neo4js_form_byte_for_byte() -> None:
    entity = _entity()
    assert neo4j_form(rich_entity(entity).props) == entity.props
    points = [(0.0, 1.0), (2.0, 3.0)]  # a list of points comes back as tuples, and stays a list of points
    plain = {"CoordList": points, "Coordinates": [1.0, 2.0], "Name": "[[1]]", "Name__type": "IFCLABEL"}
    assert neo4j_form(plain) == plain
    assert neo4j_form({"PredefinedType": {"__type": "mg_enum", "__value": "IfcWallTypeEnum::STANDARD"}}) == {
        "PredefinedType": "STANDARD"
    }


def test_what_memgraph_holds_as_it_is() -> None:
    assert holds([[1, -(2**63), 2**63 - 1], [True, 0.5, -0.0, "å 😀", None], {"t": "x", "v": [], "n": None}])
    assert not any(holds(value) for value in ([2**63], [float("nan")], ["\x00"], {"t": "\ud83d"}, [(1, 2)]))


# The constraints, made from the plans


def test_each_schema_alone_has_a_type_a_requirement_and_one_unique_global_id() -> None:
    pytest.importorskip("ifcopenshell", reason="IfcOpenShell is not installed")
    counts = {}
    for name in ("IFC2X3", "IFC4", "IFC4X3_ADD2"):
        for rich in (False, True):
            found = Counter(item.kind for item in schema_constraints([plan_of(name)], rich=rich))
            counts[name, rich] = (found["typed"], found["exists"], found["unique"])
    # The prototype had 855, 1042 and 1157 typed and 407 required for IFC2X3; a NUMBER and a LOGICAL have no one type
    # here, and a nested list that is no list of points has one only in the rich form.
    assert counts == {
        ("IFC2X3", False): (841, 407, 1),
        ("IFC2X3", True): (841, 407, 1),
        ("IFC4", False): (1021, 398, 1),
        ("IFC4", True): (1026, 398, 1),
        ("IFC4X3_ADD2", False): (1136, 443, 1),
        ("IFC4X3_ADD2", True): (1142, 443, 1),
    }


def test_a_constraint_is_made_only_where_the_schemas_agree() -> None:
    pytest.importorskip("ifcopenshell", reason="IfcOpenShell is not installed")
    ifc2x3, ifc4 = plan_of("IFC2X3"), plan_of("IFC4")
    together = set(schema_constraints([ifc2x3, ifc4]))
    alone = set(schema_constraints([ifc2x3])) | set(schema_constraints([ifc4]))
    assert together <= alone and len(alone - together) == 106
    approval = Constraint("exists", "IfcApproval", ("Identifier",))  # required in IFC2X3, optional in IFC4
    assert approval in set(schema_constraints([ifc2x3])) and approval not in together
    storey = Constraint("typed", "IfcBuildingStorey", ("Elevation",), "FLOAT")
    assert storey in together and Constraint("unique", "IfcRoot", ("GlobalId", "model_id")) in together
    sub_context = Constraint("exists", "IfcGeometricRepresentationContext", ("CoordinateSpaceDimension",))
    assert sub_context not in together, "a subclass derives it, so its nodes do not have it"


def test_enumerations_are_enum_types_where_the_schemas_have_the_same_words() -> None:
    pytest.importorskip("ifcopenshell", reason="IfcOpenShell is not installed")
    ifc2x3, ifc4 = plan_of("IFC2X3"), plan_of("IFC4")
    assert len(agreed_enums([ifc4])) == 206 and len(agreed_enums([ifc2x3, ifc4])) == 184
    kind = next(
        item
        for item in schema_constraints([ifc4], enums={"IfcWallTypeEnum"})
        if item.label == "IfcWall" and item.properties == ("PredefinedType",)
    )
    assert (kind.type, kind.enum) == ("ENUM", "IfcWallTypeEnum") and "STANDARD" in kind.words
    assert kind.statement() == "CREATE CONSTRAINT ON (n:IfcWall) ASSERT n.PredefinedType IS TYPED ENUM"


def test_the_trigger_has_the_classes_each_reference_may_point_at() -> None:
    pytest.importorskip("ifcopenshell", reason="IfcOpenShell is not installed")
    statement = reference_trigger([plan_of("IFC2X3")])
    assert statement.startswith("CREATE TRIGGER ifc_db_references ON --> CREATE BEFORE COMMIT EXECUTE")
    assert "OBJECT_PLACEMENT: [{owner: 'IfcProduct', targets: ['IfcObjectPlacement']}]" in statement
    assert statement.count("{owner: ") == 439, "the prototype's rules for IFC2X3, under 362 relationship types"
    assert "e.position IS NOT NULL" in statement, "an inverse relationship has no position and is not looked at"
