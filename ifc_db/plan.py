# This file was generated with the assistance of an AI coding tool.
"""An IFC schema as a plan for typed storage: every class with its attributes, and what each of them holds.

For each class: its supertype, whether it is abstract, the chain of it and its supertypes, its attributes by position
with whether each is derived there, and its inverse attributes. For each attribute: the class that declares it,
whether it is optional, its aggregates with their bounds, and what they hold: a simple type, an enumeration with its
words, a SELECT with the classes and defined types it may be, or a class. A backend makes its schema from the plan,
such as Memgraph's constraints. Only IfcOpenShell's schema tables are read, which read no file, and IfcOpenShell is
imported only when a plan is made, so that the graph side imports without it.
"""

from __future__ import annotations

import functools
from dataclasses import dataclass, field
from typing import Any

from ifc_db.schema import point_size, relationship_type
from ifc_db.step import StepError

UNBOUNDED = -1


@dataclass(frozen=True, slots=True)
class AttributePlan:
    """One attribute, as its declaring class ``owner`` has it. ``kinds`` are its aggregates, outermost first
    (``("list", "list")``), with the lower and upper bound of each in ``bounds`` (:data:`UNBOUNDED` for ``?``).
    ``leaf`` is what they hold: ``real``, ``integer``, ``number``, ``string``, ``boolean``, ``logical``, ``binary``,
    ``enumeration``, ``entity`` or ``select``, and ``named`` the type at the leaf by name, such as ``IfcLabel``,
    ``IfcWallTypeEnum`` or ``IfcProduct``. ``points`` is the length of the rows of a list of points, as
    :func:`~ifc_db.schema.point_size` says, and 0 otherwise."""

    name: str
    owner: str
    optional: bool
    kinds: tuple[str, ...]
    bounds: tuple[tuple[int, int], ...]
    leaf: str
    named: str | None
    points: int = 0

    @property
    def kind(self) -> str:
        """``scalar``, ``list`` or ``nested`` for values, ``ref``, ``reflist`` or ``refgrid`` for references to a
        class, ``select`` or ``selectlist`` for a SELECT, and ``other`` for anything deeper."""
        depth = len(self.kinds)
        if self.leaf == "entity":
            return ("ref", "reflist", "refgrid")[depth] if depth < 3 else "other"
        if self.leaf == "select":
            return ("select", "selectlist")[depth] if depth < 2 else "other"
        return ("scalar", "list", "nested")[depth] if depth < 3 else "other"

    @property
    def relationship(self) -> str:
        """The type of the relationships a reference of this attribute is in the graph."""
        return relationship_type(self.name)


@dataclass(frozen=True, slots=True)
class InversePlan:
    """An inverse attribute: who refers to the class, through ``attribute`` of the class ``source``. ``bounds`` are
    those of its SET or BAG, and None for a single one."""

    name: str
    source: str
    attribute: str
    bounds: tuple[int, int] | None


@dataclass(slots=True)
class ClassPlan:
    """A class: its own attributes, all of them by position with whether each is derived here, the class and its
    supertypes nearest first, and its inverse attributes, its supertypes' too."""

    name: str
    supertype: str | None
    abstract: bool
    own: tuple[AttributePlan, ...]
    attributes: tuple[AttributePlan, ...] = ()
    derived: tuple[bool, ...] = ()
    chain: tuple[str, ...] = ()
    inverses: tuple[InversePlan, ...] = ()


@dataclass(slots=True)
class Plan:
    """A schema, such as ``IFC4``: its classes, its enumerations with their words, its defined types with their
    aggregates and leaf, and its SELECTs with the classes and the defined types each may be."""

    name: str
    classes: dict[str, ClassPlan] = field(default_factory=dict)
    enums: dict[str, tuple[str, ...]] = field(default_factory=dict)
    types: dict[str, tuple[tuple[str, ...], str]] = field(default_factory=dict)
    selects: dict[str, tuple[frozenset[str], frozenset[str]]] = field(default_factory=dict)

    def subclasses(self, name: str) -> list[str]:
        """The class and every class below it, by name."""
        return sorted(cls.name for cls in self.classes.values() if name in cls.chain)

    def targets(self, attribute: AttributePlan) -> frozenset[str]:
        """The classes a reference of the attribute may point at: its class, or the classes of its SELECT."""
        if attribute.leaf == "entity":
            return frozenset((attribute.named or "",))
        if attribute.leaf == "select":
            return self.selects[attribute.named or ""][0]
        return frozenset()


@functools.cache
def plan_of(name: str) -> Plan:
    """The plan of the schema IfcOpenShell knows by ``name``. Made once and kept: treat it as read-only."""
    try:
        from ifcopenshell import ifcopenshell_wrapper
    except ModuleNotFoundError as exc:  # pragma: no cover - depends on the optional extra
        if exc.name != "ifcopenshell":
            raise  # it is there but could not load, as under a memory limit too low for its libraries
        raise StepError("IfcOpenShell is not installed; install ifc-db with the extra 'ifcopenshell'") from exc
    try:
        schema: Any = ifcopenshell_wrapper.schema_by_name(name)
    except RuntimeError as exc:
        raise StepError(f"IfcOpenShell knows no schema named {name[:40]!r}") from exc
    plan = Plan(schema.name())
    entities = []
    for declaration in schema.declarations():
        if declaration.as_entity():
            entities.append(declaration.as_entity())
        elif declaration.as_enumeration_type():
            plan.enums[declaration.name()] = tuple(declaration.as_enumeration_type().enumeration_items())
            plan.types[declaration.name()] = ((), "enumeration")
        elif declaration.as_type_declaration():
            kinds, _bounds, leaf, _named = _shape(declaration.as_type_declaration().declared_type())
            plan.types[declaration.name()] = (kinds, leaf)
        elif declaration.as_select_type():
            classes: set[str] = set()
            types: set[str] = set()
            _members(declaration.as_select_type(), classes, types)
            plan.selects[declaration.name()] = (frozenset(classes), frozenset(types))
    for entity in entities:
        supertype = entity.supertype()
        own = tuple(_attribute(attribute, entity.name()) for attribute in entity.attributes())
        plan.classes[entity.name()] = ClassPlan(
            entity.name(), supertype.name() if supertype else None, bool(entity.is_abstract()), own
        )
    for entity in entities:
        cls = plan.classes[entity.name()]
        chain = [cls.name]
        while (above := plan.classes[chain[-1]].supertype) is not None:
            chain.append(above)
        cls.chain = tuple(chain)
        cls.attributes = tuple(attribute for name in reversed(chain) for attribute in plan.classes[name].own)
        cls.derived = tuple(bool(flag) for flag in entity.derived())
        cls.inverses = tuple(_inverse(inverse) for inverse in entity.all_inverse_attributes())
        if len(cls.attributes) != len(cls.derived):
            raise StepError(f"the plan of {cls.name} does not have the attributes IfcOpenShell has")
    return plan


def _shape(declared: Any) -> tuple[tuple[str, ...], tuple[tuple[int, int], ...], str, str | None]:
    aggregate = declared.as_aggregation_type()
    if aggregate:
        kinds, bounds, leaf, named = _shape(aggregate.type_of_element())
        bound = (int(aggregate.bound1()), int(aggregate.bound2()))
        return (aggregate.type_of_aggregation_string(), *kinds), (bound, *bounds), leaf, named
    named_type = declared.as_named_type()
    if named_type:
        declaration = named_type.declared_type()
        if declaration.as_type_declaration():
            kinds, bounds, leaf, _inner = _shape(declaration.as_type_declaration().declared_type())
            return kinds, bounds, leaf, declaration.name()
        if declaration.as_enumeration_type():
            return (), (), "enumeration", declaration.name()
        if declaration.as_select_type():
            return (), (), "select", declaration.name()
        return (), (), "entity", declaration.name()
    return (), (), declared.as_simple_type().declared_type(), None


def _members(select: Any, classes: set[str], types: set[str]) -> None:
    for member in select.select_list():
        if member.as_select_type():
            _members(member.as_select_type(), classes, types)
        elif member.as_entity():
            classes.add(member.name())
        else:
            types.add(member.name())


def _attribute(attribute: Any, owner: str) -> AttributePlan:
    declared = attribute.type_of_attribute()
    kinds, bounds, leaf, named = _shape(declared)
    return AttributePlan(
        attribute.name(), owner, bool(attribute.optional()), kinds, bounds, leaf, named, point_size(declared)
    )


def _inverse(inverse: Any) -> InversePlan:
    single = inverse.type_of_aggregation() == inverse.unspecified_type
    bounds = None if single else (int(inverse.bound1()), int(inverse.bound2()))
    return InversePlan(inverse.name(), inverse.entity_reference().name(), inverse.attribute_reference().name(), bounds)
