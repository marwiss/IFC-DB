# This file was generated with the assistance of an AI coding tool.
"""Memgraph: today's Cypher, and as a choice the richer form that Memgraph holds and Neo4j does not.

With ``rich=False``, the default, the backend writes what :class:`~ifc_db.backends.cypher.CypherBackend` writes, and
the graph has Neo4j's form. With ``rich=True`` a nested list that is no list of points (``$rows`` in the records) and
a list or a map in tagged JSON (an attribute whose ``__type`` is ``$json``, and ``ifc_args``) are Memgraph's own
nested lists and maps, so that a query can reach into them, as ``n.CoordIndex[0][2]``. A value Memgraph cannot be
trusted to hold as it is stays JSON text: an integer beyond 64 bits, a string with NUL or half of a surrogate pair,
and text that would not come back as the same JSON. Such a model has ``form_version`` 3 on its ``Model``.

Whatever is stored, what is read back for an export has Neo4j's form: a nested list and the lists and maps of tagged
JSON go back to the JSON text Neo4j holds, byte for byte, and an ENUM value to its word. So the records and the file
are the same from either database.
"""

from __future__ import annotations

import dataclasses
import json
import math
from collections.abc import Mapping, Sequence
from typing import Any, ClassVar

from ifc_db.backends.cypher import CypherBackend
from ifc_db.graph import Graph
from ifc_db.lossless import ALL_ARGUMENTS, TAGGED, TYPE_SUFFIX
from ifc_db.records import NewEntity

RICH_FORM_VERSION = 3  # the form_version of a model in the richer form; FORM_VERSION stays that of Neo4j's form
_INTEGER = 2**63
_ENUM = "mg_enum"  # how an ENUM value comes over Bolt: {"__type": "mg_enum", "__value": "Enum::WORD"}


class MemgraphBackend(CypherBackend):
    """Memgraph through any graph with ``run``, such as :class:`~ifc_db.graph.Neo4jGraph`. ``rich`` keeps nested lists
    and tagged JSON as Memgraph's lists and maps. It has ``run`` too, so that it can stand where a graph is asked for,
    as in :func:`~ifc_db.files.import_file`."""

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
