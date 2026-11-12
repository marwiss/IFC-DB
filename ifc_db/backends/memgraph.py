# This file was generated with the assistance of an AI coding tool.
"""Memgraph: today's Cypher, and as a choice the richer form that Memgraph holds and Neo4j does not, with the schema's
constraints after a load.

With ``rich=False``, the default, the backend writes what :class:`~ifc_db.backends.cypher.CypherBackend` writes, and
the graph has Neo4j's form. With ``rich=True`` a nested list that is no list of points (``$rows`` in the records) and
a list or a map in tagged JSON (an attribute whose ``__type`` is ``$json``, and ``ifc_args``) are Memgraph's own
nested lists and maps, so that a query can reach into them, as ``n.CoordIndex[0][2]``. A value Memgraph cannot be
trusted to hold as it is stays JSON text: an integer beyond 64 bits, a string with NUL or half of a surrogate pair,
and text that would not come back as the same JSON. Such a model has ``form_version`` 3 on its ``Model``.

Whatever is stored, what is read back for an export has Neo4j's form: a nested list and the lists and maps of tagged
JSON go back to the JSON text Neo4j holds, byte for byte, and an ENUM value to its word. So the records and the file
are the same from either database.

:meth:`MemgraphBackend.apply_constraints` is the strict mode: after a load, Memgraph refuses a change that gives an
attribute a value of the wrong type, takes a required value away, gives a model a GlobalId twice, or points a reference
at a class the schema does not allow there. A file that breaks the schema still loads, since the constraints come
after it, and what the file broke is in the answer instead. :meth:`MemgraphBackend.drop_constraints` takes them away
again, before another file is loaded.
"""

from __future__ import annotations

import dataclasses
import json
import math
import time
from collections.abc import Container, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, ClassVar

from ifc_db.backends.cypher import CypherBackend
from ifc_db.graph import UNIQUE, Graph, Neo4jGraph, rebuild_point_indexes
from ifc_db.lossless import ALL_ARGUMENTS, TAGGED, TYPE_SUFFIX
from ifc_db.plan import AttributePlan, Plan, plan_of
from ifc_db.records import BATCH, NewEntity
from ifc_db.schema import safe_identifier
from ifc_db.step import StepError

RICH_FORM_VERSION = 3  # the form_version of a model in the richer form; FORM_VERSION stays that of Neo4j's form
TRIGGER = "ifc_db_references"
_INTEGER = 2**63
_ENUM = "mg_enum"  # how an ENUM value comes over Bolt: {"__type": "mg_enum", "__value": "Enum::WORD"}
_TYPES = {"real": "FLOAT", "integer": "INTEGER", "string": "STRING", "boolean": "BOOLEAN", "binary": "STRING"}
_VALUES = ("scalar", "list", "nested")
_REFERENCES = ("ref", "reflist", "refgrid", "select", "selectlist")
_REFUSAL = 300  # the most of a refusal's text that is kept
_SHOWN = {"BOOL": "BOOLEAN"}  # SHOW CONSTRAINT INFO's name of a type, where it is not the one CREATE and DROP take


class MemgraphBackend(CypherBackend):
    """Memgraph through any graph with ``run``, such as :class:`~ifc_db.graph.Neo4jGraph`, which has ``ddl`` too for
    the constraints. ``rich`` keeps nested lists and tagged JSON as Memgraph's lists and maps. The backend has ``run``
    as well, so that it can stand where a graph is asked for, as in :func:`~ifc_db.files.import_file`."""

    name: ClassVar[str] = "memgraph"

    def __init__(self, graph: Graph, *, rich: bool = False) -> None:
        super().__init__(graph)
        self.rich = rich

    async def run(self, query: str, /, **params: Any) -> list[dict[str, Any]]:
        return await self.graph.run(query, **params)

    async def start_import(self, model_id: str, form_version: int) -> None:
        await super().start_import(model_id, RICH_FORM_VERSION if self.rich else form_version)

    async def set_facts(self, model_id: str, facts: Mapping[str, Any]) -> None:
        if self.rich and "form_version" in facts:
            facts = {**facts, "form_version": RICH_FORM_VERSION}
        await super().set_facts(model_id, facts)

    async def add_entities(self, model_id: str, entities: Sequence[NewEntity]) -> None:
        await super().add_entities(model_id, [rich_entity(entity) for entity in entities] if self.rich else entities)

    async def entity_page(self, model_id: str, steps: Sequence[int]) -> list[tuple[int, dict[str, Any], list[Any]]]:
        page = await super().entity_page(model_id, steps)
        return [(step, neo4j_form(properties), references) for step, properties, references in page]

    # The strict mode

    async def apply_constraints(self, *plans: Plan, trigger: bool = True, enums: bool = False) -> dict[str, Any]:
        """Make the constraints of the schemas, those in ``plans`` and those of the models in the database, where they
        all agree (:func:`schema_constraints`), and the trigger over the references (:func:`reference_trigger`).
        ``enums`` makes the enumerations Memgraph's ENUM types and their values ENUM values, which queries that look for
        a word then no longer find. What is there already and still agreed on stays; what is no longer agreed on goes.

        Never raises for a constraint Memgraph refuses, as it does one the data breaks already: the answer has the
        schemas, how many of each kind were made, how many a schema alone would have had that the schemas together did
        not agree on, what was refused and why, and the seconds it took."""
        started = time.perf_counter()
        report: dict[str, Any] = {
            "schemas": [],
            "typed": 0,
            "exists": 0,
            "unique": 0,
            "enums": 0,
            "trigger": False,
            "disagreed": 0,
            "refused": [],
        }
        try:
            every = await self._plans(plans)
        except StepError as exc:
            report["refused"].append({"constraint": "all of them", "why": str(exc)[:_REFUSAL]})
            return report
        report["schemas"] = [plan.name for plan in every]
        made_enums: set[str] = set()
        if enums:
            for name, words in agreed_enums(every).items():
                values = ", ".join(f"`{safe_identifier(word)}`" for word in words)
                why = await self._ddl(f"CREATE ENUM {safe_identifier(name)} VALUES {{ {values} }}")
                if why is None:
                    made_enums.add(name)
                else:
                    report["refused"].append({"constraint": f"ENUM {name}", "why": why})
            report["enums"] = len(made_enums)
        wanted = schema_constraints(every, rich=self.rich, enums=made_enums)
        if len(every) > 1:  # what a schema alone would have, which the schemas together do not agree on
            alone = {item for plan in every for item in schema_constraints([plan], rich=self.rich, enums=made_enums)}
            report["disagreed"] = len(alone - set(wanted))
        there = await self._constraints()
        for constraint in there - set(wanted):
            why = await self._drop(constraint)
            if why is not None:
                report["refused"].append({"constraint": constraint.statement("DROP"), "why": why})
        for constraint in wanted:
            if constraint not in there:
                if constraint.enum:
                    await self._as_enum(constraint)
                why = await self._ddl(constraint.statement())
                if why is not None:
                    report["refused"].append({"constraint": constraint.statement(), "why": why})
                    if constraint.enum:
                        await self._as_words(constraint)
                    continue
            report[constraint.kind] += 1
        await self._drop_trigger()
        if trigger:
            statement = reference_trigger(every)
            why = await self._ddl(statement)
            report["trigger"] = why is None
            if why is not None:
                report["refused"].append({"constraint": f"TRIGGER {TRIGGER}", "why": why})
        report["seconds"] = round(time.perf_counter() - started, 3)
        return report

    async def drop_constraints(self) -> int:
        """Take away what :meth:`apply_constraints` made, so that a file that breaks the schema can be loaded again:
        its constraints and its trigger, with ENUM values turned back into words. The ENUM types stay, and so do the
        constraints of :func:`~ifc_db.graph.ensure_schema`. Returns how many constraints were taken away, and raises
        when one stays, since it would refuse the next load."""
        there = await self._constraints()
        refused = [why for constraint in there if (why := await self._drop(constraint)) is not None]
        await self._drop_trigger()
        if refused:
            raise RuntimeError(f"{len(refused)} of Memgraph's constraints could not be taken away: {refused[0]}")
        return len(there)

    async def _drop_trigger(self) -> None:
        """Only when it is there: Memgraph refuses to drop what is not there with a transient error, which is tried
        again for half a minute."""
        if any(TRIGGER in row.values() for row in await self._info("SHOW TRIGGERS")):
            await self._ddl(f"DROP TRIGGER {TRIGGER}")

    async def _plans(self, plans: Iterable[Plan]) -> list[Plan]:
        found = {plan.name: plan for plan in plans}
        rows = await self.graph.run(
            "MATCH (m:Model) WHERE coalesce(m.format, 'step') = 'step' AND m.schema IS NOT NULL "
            "RETURN DISTINCT m.schema AS schema"
        )
        for row in rows:
            plan = plan_of(str(row["schema"]))
            found.setdefault(plan.name, plan)
        return [found[name] for name in sorted(found)]

    async def _ddl(self, statement: str) -> str | None:
        """A schema statement on its own: None when it is made or was there, and otherwise why Memgraph refused it."""
        ddl = getattr(self.graph, "ddl", None)
        try:
            await (ddl(statement) if ddl is not None else self.graph.run(statement))
        except Exception as exc:  # the refusal is the answer
            lines = [line for line in str(exc).splitlines() if line.strip()] or [type(exc).__name__]
            return lines[0][:_REFUSAL]
        return None

    async def _constraints(self) -> set[Constraint]:
        """The constraints in the database that :meth:`apply_constraints` makes: all but those of ensure_schema."""
        rows = await self._info("SHOW CONSTRAINT INFO")
        found = set()
        for row in rows:
            kind, label, given = row.get("constraint type"), str(row.get("label")), row.get("properties")
            names = tuple(str(name) for name in given) if isinstance(given, list) else (str(given),)
            if kind == "unique" and len(names) == 1 and (label, names[0]) in UNIQUE:
                continue
            if kind == "exists":
                found.add(Constraint("exists", label, names))
            elif kind == "unique":
                found.add(Constraint("unique", label, tuple(sorted(names))))
            elif kind == "data_type":
                data_type = _SHOWN.get(str(row.get("data_type")), str(row.get("data_type")))
                found.add(Constraint("typed", label, names, data_type, "?" if data_type == "ENUM" else ""))
        return found

    async def _info(self, statement: str) -> list[dict[str, Any]]:
        """An information query, which Memgraph answers only in a transaction of its own."""
        driver = getattr(self.graph, "driver", None)
        if driver is None:
            return await self.graph.run(statement)
        async with driver.session(database=getattr(self.graph, "database", None)) as session:
            result = await session.run(statement)
            return [record.data() async for record in result]

    async def _drop(self, constraint: Constraint) -> str | None:
        """Drop a constraint, and turn its ENUM values back into words. Returns why Memgraph refused, or None."""
        why = await self._ddl(constraint.statement("DROP"))
        if why is None and constraint.enum:
            await self._as_words(constraint)
        return why

    async def _as_enum(self, constraint: Constraint) -> None:
        """The words of an enumeration as its ENUM values, where they are words of it; any other value stays as it is,
        and the constraint is refused for it."""
        label, name = safe_identifier(constraint.label), safe_identifier(constraint.properties[0])
        await self.graph.run(
            f"MATCH (n:{label}) WHERE n.{name} IN $words SET n.{name} = ToEnum($enum, n.{name})",
            words=list(constraint.words),
            enum=constraint.enum,
        )

    async def _as_words(self, constraint: Constraint) -> None:
        """ENUM values back as their words."""
        label, name = safe_identifier(constraint.label), safe_identifier(constraint.properties[0])
        rows = await self.graph.run(f"MATCH (n:{label}) WHERE n.{name} IS NOT NULL RETURN n.id AS id, n.{name} AS v")
        words = [
            {"id": row["id"], "word": neo4j_form({"v": row["v"]})["v"]}
            for row in rows
            if isinstance(row["v"], dict) and row["v"].get("__type") == _ENUM
        ]
        for start in range(0, len(words), BATCH):
            await self.graph.run(
                f"UNWIND $rows AS row MATCH (n:Entity {{id: row.id}}) SET n.{name} = row.word",
                rows=words[start : start + BATCH],
            )

    # Spatial layer

    async def refresh_indexes(self) -> None:
        """Memgraph 3.14 does not keep a point index up to date: a point set after the index was made is not found
        through it, so the index is made anew (ADR 0020). That needs a :class:`~ifc_db.graph.Neo4jGraph`, for its
        ``ddl``."""
        if not isinstance(self.graph, Neo4jGraph):
            raise TypeError("making the point index anew needs a Neo4jGraph")
        await rebuild_point_indexes(self.graph, "memgraph")


@dataclass(frozen=True)
class Constraint:
    """One of Memgraph's constraints on the nodes of a label: ``typed``, with Memgraph's name of the type, ``exists``,
    or ``unique`` over the properties together. ``enum`` and ``words`` are those of an ENUM type."""

    kind: str
    label: str
    properties: tuple[str, ...]
    type: str = ""
    enum: str = dataclasses.field(default="", compare=False)
    words: tuple[str, ...] = dataclasses.field(default=(), compare=False)

    def statement(self, verb: str = "CREATE") -> str:
        label = safe_identifier(self.label)
        names = [f"n.{safe_identifier(name)}" for name in self.properties]
        if self.kind == "typed":
            return f"{verb} CONSTRAINT ON (n:{label}) ASSERT {names[0]} IS TYPED {safe_identifier(self.type)}"
        if self.kind == "exists":
            return f"{verb} CONSTRAINT ON (n:{label}) ASSERT EXISTS ({names[0]})"
        return f"{verb} CONSTRAINT ON (n:{label}) ASSERT {', '.join(names)} IS UNIQUE"


def schema_constraints(plans: Sequence[Plan], *, rich: bool = False, enums: Container[str] = ()) -> list[Constraint]:
    """The constraints every schema in ``plans`` agrees on.

    For every attribute that holds values, on the label of the class that declares it, which each subclass has: its
    type, as this backend stores it, and that it is there, where the schema asks for it and no subclass derives it. A
    schema without the class has no node with its label, and does not count. The enumerations in ``enums`` are ENUM
    types and the others strings. Last, a GlobalId once in a model."""
    derived = [_derived_below(plan) for plan in plans]
    found: list[Constraint] = []
    declared = sorted({(item.owner, item.name) for plan in plans for cls in plan.classes.values() for item in cls.own})
    for label, name in declared:
        types: list[tuple[str, str, tuple[str, ...]] | None] = []
        required: list[bool] = []
        for plan, below in zip(plans, derived, strict=True):
            cls = plan.classes.get(label)
            if cls is None:
                continue
            attribute = next((item for item in cls.attributes if item.name == name), None)
            if attribute is None:
                required.append(False)
                continue
            types.append(_type(attribute, plan, rich, enums))
            required.append(not attribute.optional and attribute.kind in _VALUES and (label, name) not in below)
        if types[0] is not None and all(found_type == types[0] for found_type in types):
            data_type, enum, words = types[0]
            found.append(Constraint("typed", label, (name,), data_type, enum, words))
        if all(required):
            found.append(Constraint("exists", label, (name,)))
    if all("GlobalId" in {item.name for item in plan.classes["IfcRoot"].own} for plan in plans):
        found.append(Constraint("unique", "IfcRoot", ("GlobalId", "model_id")))  # in order, as they are read back
    return found


def _type(
    attribute: AttributePlan, plan: Plan, rich: bool, enums: Container[str]
) -> tuple[str, str, tuple[str, ...]] | None:
    """Memgraph's type of what the backend stores for an attribute, with the ENUM type and its words, or None where
    that is not one type: a NUMBER is an integer or a float, a LOGICAL a boolean or ``UNKNOWN``, a SELECT a value of
    any of its types, and a nested list that is no list of points JSON text in Neo4j's form, unless it is empty."""
    if attribute.kind == "scalar":
        if attribute.leaf == "enumeration" and (attribute.named or "") in enums:
            return "ENUM", attribute.named or "", plan.enums[attribute.named or ""]
        found = "STRING" if attribute.leaf == "enumeration" else _TYPES.get(attribute.leaf)
        return (found, "", ()) if found else None
    if attribute.kind == "list" or (attribute.kind == "nested" and (rich or attribute.points)):
        return "LIST", "", ()
    return None


def _derived_below(plan: Plan) -> set[tuple[str, str]]:
    """``(label, attribute)`` where a class with the label derives the attribute, which its nodes then do not have."""
    return {
        (label, attribute.name)
        for cls in plan.classes.values()
        for attribute, derived in zip(cls.attributes, cls.derived, strict=True)
        if derived
        for label in cls.chain
    }


def agreed_enums(plans: Sequence[Plan]) -> dict[str, tuple[str, ...]]:
    """The enumerations that an attribute holds as such, with their words, where every schema that has them has the
    same words."""
    used = {
        item.named
        for plan in plans
        for cls in plan.classes.values()
        for item in cls.own
        if item.kind == "scalar" and item.leaf == "enumeration" and item.named
    }
    found = {}
    for name in sorted(used):
        words = [plan.enums[name] for plan in plans if name in plan.enums]
        if all(set(other) == set(words[0]) for other in words):
            found[name] = words[0]
    return found


def reference_trigger(plans: Sequence[Plan]) -> str:
    """A trigger that refuses a reference to a class the schema does not allow there, when the transaction that makes
    it commits. A reference is a relationship with a ``position``; an inverse one has none and is not looked at, nor is
    a relationship no attribute is named after. A reference passes when one schema allows it: the class it comes from
    declares the attribute, and the class it points at is one of those the attribute may point at in that schema.

    A trigger takes no parameters, so the rules stand in its text. They are names of the schemas, never of a file,
    and each has passed :func:`~ifc_db.schema.safe_identifier`."""
    rules: dict[str, dict[str, set[str]]] = {}
    for plan in plans:
        for cls in plan.classes.values():
            for attribute in cls.own:
                targets = plan.targets(attribute)
                if targets and attribute.kind in _REFERENCES:
                    rules.setdefault(attribute.relationship, {}).setdefault(cls.name, set()).update(targets)
    entries = []
    for relationship, owners in sorted(rules.items()):
        items = ", ".join(
            f"{{owner: '{safe_identifier(owner)}', targets: [{', '.join(map(_quoted, sorted(targets)))}]}}"
            for owner, targets in sorted(owners.items())
        )
        entries.append(f"{safe_identifier(relationship)}: [{items}]")
    return (
        f"CREATE TRIGGER {TRIGGER} ON --> CREATE BEFORE COMMIT EXECUTE "
        f"WITH createdEdges AS edges, {{{', '.join(entries)}}} AS rules UNWIND edges AS e "
        "WITH e, rules[type(e)] AS declared, labels(startNode(e)) AS source, labels(endNode(e)) AS target "
        "WHERE e.position IS NOT NULL AND declared IS NOT NULL AND none(rule IN declared WHERE rule.owner IN source "
        "AND any(name IN rule.targets WHERE name IN target)) "
        "RETURN assert(false, 'a reference to a class the schema does not allow there')"
    )


def _quoted(name: str) -> str:
    return f"'{safe_identifier(name)}'"


def rich_entity(entity: NewEntity) -> NewEntity:
    """The instance with its nested lists, and the lists and maps of its tagged JSON, as they are, where Memgraph holds
    them and they read back as the same text."""
    props = dict(entity.props)
    for key, rows in entity.rows.items():
        if holds(rows) and json.dumps(rows, sort_keys=True) == props.get(key):
            props[key] = rows
    for key, value in entity.props.items():
        if isinstance(value, str) and (key == ALL_ARGUMENTS or entity.props.get(key + TYPE_SUFFIX) == TAGGED):
            found = json.loads(value)
            if isinstance(found, list | dict) and holds(found) and json.dumps(found, sort_keys=True) == value:
                props[key] = found
    return dataclasses.replace(entity, props=props)


def holds(value: Any) -> bool:
    """Whether Memgraph holds a value as it is, inside a list or a map: booleans, 64-bit integers, finite floats,
    strings without NUL or half of a surrogate pair, nulls, which Memgraph 3.14 keeps in a list and a map (measured),
    and lists and maps of them."""
    if value is None or isinstance(value, bool):
        return True
    if isinstance(value, int):
        return -_INTEGER <= value < _INTEGER
    if isinstance(value, float):
        return math.isfinite(value)
    if isinstance(value, str):
        return not any(ord(character) == 0 or 0xD800 <= ord(character) <= 0xDFFF for character in value)
    if isinstance(value, list):
        return all(holds(item) for item in value)
    if isinstance(value, dict):
        return all(isinstance(key, str) and holds(key) and holds(item) for key, item in value.items())
    return False


def neo4j_form(properties: Mapping[str, Any]) -> dict[str, Any]:
    """A node's properties as Neo4j holds them: tagged JSON and nested lists as JSON text, and an ENUM as its word.
    What Neo4j's form has already is left as it is; a list of points is a list of tuples, not of lists."""
    found: dict[str, Any] = {}
    for key, value in properties.items():
        if isinstance(value, dict) and value.get("__type") == _ENUM:
            value = str(value["__value"]).split("::", 1)[-1]
        elif not isinstance(value, str) and (key == ALL_ARGUMENTS or properties.get(key + TYPE_SUFFIX) == TAGGED):
            value = json.dumps(value, sort_keys=True)
        elif isinstance(value, list) and value and all(isinstance(item, list) for item in value):
            value = json.dumps(value, sort_keys=True)
        found[key] = value
    return found
