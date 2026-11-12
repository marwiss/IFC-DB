# This file was generated with the assistance of an AI coding tool.
"""The schema as a plan, held to the counts the prototype measured (fas 16). Skipped without IfcOpenShell."""

from __future__ import annotations

import pytest

pytest.importorskip("ifcopenshell", reason="IfcOpenShell is not installed")

from ifc_db.plan import UNBOUNDED, AttributePlan, Plan, plan_of
from ifc_db.step import StepError

SCHEMAS = ("IFC2X3", "IFC4", "IFC4X3_ADD2")


def _own(plan: Plan) -> list[AttributePlan]:
    return [attribute for cls in plan.classes.values() for attribute in cls.own]


def _references(plan: Plan) -> list[AttributePlan]:
    """The attributes a reference to a class can stand in: a class, or a SELECT with classes among its members."""
    return [attribute for attribute in _own(plan) if plan.targets(attribute)]


@pytest.mark.parametrize(
    ("schema", "classes", "values", "references", "names", "shared", "differ"),
    [
        ("IFC2X3", 653, 855, 439, 362, 48, 15),
        ("IFC4", 776, 1042, 409, 310, 55, 21),
        ("IFC4X3_ADD2", 876, 1157, 440, 329, 60, 24),
    ],
)
def test_the_plan_has_the_counts_the_prototype_measured(
    schema: str, classes: int, values: int, references: int, names: int, shared: int, differ: int
) -> None:
    """Classes, abstract ones too; attributes that hold values (a typed column or a type constraint each); references,
    the relationship types they are, how many of those more than one class declares, and how many of those with
    another class or SELECT at the end."""
    plan = plan_of(schema)
    assert len(plan.classes) == classes
    assert sum(attribute.kind in ("scalar", "list", "nested") for attribute in _own(plan)) == values
    by_type: dict[str, list[AttributePlan]] = {}
    for attribute in _references(plan):
        by_type.setdefault(attribute.relationship, []).append(attribute)
    assert sum(map(len, by_type.values())) == references and len(by_type) == names
    several = [declared for declared in by_type.values() if len(declared) > 1]
    assert len(several) == shared
    assert sum(len({attribute.named for attribute in declared}) > 1 for declared in several) == differ


def test_ifc2x3_has_the_enumerations_and_the_required_values_of_the_prototype() -> None:
    plan = plan_of("IFC2X3")
    assert len(plan.enums) == 164
    derived = {
        (attribute.owner, attribute.name)
        for cls in plan.classes.values()
        for attribute, flag in zip(cls.attributes, cls.derived, strict=True)
        if flag
    }
    required = [
        attribute
        for attribute in _own(plan)
        if attribute.kind in ("scalar", "list", "nested")
        and not attribute.optional
        and (attribute.owner, attribute.name) not in derived
    ]
    assert len(required) == 407
    assert sum(bool(classes) for classes, _types in plan_of("IFC4X3_ADD2").selects.values()) == 45


def test_a_class_has_its_chain_its_attributes_by_position_and_its_inverses() -> None:
    plan = plan_of("IFC4")
    storey = plan.classes["IfcBuildingStorey"]
    assert storey.chain[:3] == ("IfcBuildingStorey", "IfcSpatialStructureElement", "IfcSpatialElement")
    assert storey.chain[-1] == "IfcRoot" and not storey.abstract and plan.classes["IfcRoot"].abstract
    assert [attribute.name for attribute in storey.attributes][:2] == ["GlobalId", "OwnerHistory"]
    global_id, elevation = storey.attributes[0], storey.attributes[-1]
    assert (global_id.owner, global_id.optional, global_id.leaf, global_id.named) == (
        "IfcRoot",
        False,
        "string",
        "IfcGloballyUniqueId",
    )
    assert (elevation.name, elevation.owner, elevation.optional, elevation.kind) == (
        "Elevation",
        "IfcBuildingStorey",
        True,
        "scalar",
    )
    inverse = next(inverse for inverse in storey.inverses if inverse.name == "IsDefinedBy")
    assert (inverse.source, inverse.attribute, inverse.bounds) == (
        "IfcRelDefinesByProperties",
        "RelatedObjects",
        (0, UNBOUNDED),
    )
    assert plan.subclasses("IfcBuildingStorey") == ["IfcBuildingStorey"]
    assert "IfcWallStandardCase" in plan.subclasses("IfcWall")


def test_an_attribute_has_its_bounds_its_points_its_words_and_its_targets() -> None:
    plan = plan_of("IFC4")
    coordinates = plan.classes["IfcCartesianPointList3D"].attributes[0]
    assert (coordinates.kind, coordinates.bounds, coordinates.points) == ("nested", ((1, UNBOUNDED), (3, 3)), 3)
    faces = next(
        attribute for attribute in plan.classes["IfcTriangulatedFaceSet"].attributes if attribute.name == "CoordIndex"
    )
    assert (faces.kind, faces.leaf, faces.points) == ("nested", "integer", 0)
    kind = next(attribute for attribute in plan.classes["IfcWall"].attributes if attribute.name == "PredefinedType")
    assert kind.leaf == "enumeration" and "STANDARD" in plan.enums[kind.named or ""]
    placement = next(attribute for attribute in plan.classes["IfcProduct"].own if attribute.name == "ObjectPlacement")
    assert placement.relationship == "OBJECT_PLACEMENT" and plan.targets(placement) == {"IfcObjectPlacement"}
    value = next(
        attribute for attribute in plan.classes["IfcPropertySingleValue"].own if attribute.name == "NominalValue"
    )
    assert value.kind == "select" and plan.targets(value) == frozenset() and "IfcLabel" in plan.selects["IfcValue"][1]
    sub_context = plan.classes["IfcGeometricRepresentationSubContext"]
    assert [
        attribute.name for attribute, flag in zip(sub_context.attributes, sub_context.derived, strict=True) if flag
    ] == [
        "CoordinateSpaceDimension",
        "Precision",
        "WorldCoordinateSystem",
        "TrueNorth",
    ]


def test_a_plan_is_made_once_and_an_unknown_schema_is_refused() -> None:
    assert plan_of("IFC4") is plan_of("IFC4")
    with pytest.raises(StepError, match="no schema"):
        plan_of("IFC9")
