# This file was generated with the assistance of an AI coding tool.
"""Named queries on a model in the graph: what a reader asks of a model, by name and with parameters.

How many elements of each class a model has, which storeys and spaces, how large they are, what the walls are made of,
which value a property has. A caller asks by name and gets rows back, and never writes Cypher of its own, so nothing
outside this package needs to know the graph's form: that a class and its supertypes are labels, that a typed value has
its keyword in ``NominalValue__type``, which way ``RELATED_ELEMENTS`` and ``RELATING_STRUCTURE`` point, and the four
forms a material comes in. :data:`QUERIES` is the catalogue, :func:`catalogue` the same as plain data for a listing,
:func:`run_query` runs one, and :func:`property_values` looks one property up for a list of GlobalIds.

Every statement names its model by id, takes values only as parameters and only reads. The queries use the forward
relationships, which every form of the graph has.

The catalogue is Cypher, so that a program can add a query of its own to :data:`QUERIES`. A backend asks a query in its
database's language: Neo4j and Memgraph the catalogue's Cypher, and another backend a text of its own for each query
it has (:meth:`~ifc_db.backends.base.Backend.has_query`); a query it has no text for is an :class:`UnknownQuery` there.
"""

from __future__ import annotations

import base64
import json
import math
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from ifc_db.graph import WHOLE, Graph
from ifc_db.lossless import TAGGED

if TYPE_CHECKING:
    from ifc_db.backends.base import Backend

MAX_ROWS = 10_000  # at most this many rows in an answer, unless the caller asks for fewer
TIMEOUT_SECONDS = 10.0  # at most this long for a query to run, unless the caller says otherwise
MAX_GLOBAL_IDS = 1_000  # at most this many GlobalIds in one lookup

_MODEL = f"""
MATCH (m:Model {{id: $model_id}})
WHERE {WHOLE}
"""
_CLASS = re.compile(r"^Ifc[A-Za-z0-9]{1,64}$")
_GUID = re.compile(r"^[0-9A-Za-z_$]{22}$")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
KINDS = ("text", "class", "global_id")


class InvalidParameters(ValueError):
    """The parameters do not fit the query; the message says which and why."""


class UnknownQuery(LookupError):
    """There is no query by that name."""


@dataclass(frozen=True)
class Parameter:
    """One parameter of a query. ``kind`` says what it must look like: ``text`` is 1 to 255 characters with no control
    characters, ``class`` the name of an IFC class, and ``global_id`` 22 characters of IFC's base 64."""

    name: str
    description: str
    required: bool = False
    kind: str = "text"

    def value_of(self, raw: str) -> str:
        if not isinstance(raw, str):
            raise InvalidParameters(f"{self.name} must be text")
        if self.kind == "class":
            if not _CLASS.match(raw):
                raise InvalidParameters(f"{self.name} must be the name of an IFC class, such as IfcWall")
        elif self.kind == "global_id":
            if not _GUID.match(raw):
                raise InvalidParameters(f"{self.name} must be a GlobalId: 22 characters of IFC's base 64")
        elif not 1 <= len(raw) <= 255 or _CONTROL.search(raw):
            raise InvalidParameters(f"{self.name} must be 1 to 255 characters, with no control characters")
        return raw


@dataclass(frozen=True)
class NamedQuery:
    """A query by name: what it answers, the columns of its rows in order, and the parameters it takes."""

    name: str
    description: str
    columns: tuple[str, ...]
    body: str
    parameters: tuple[Parameter, ...] = field(default=())
    shape: Callable[[dict[str, Any]], dict[str, Any]] | None = None  # what is done to each row before it is given

    @property
    def cypher(self) -> str:
        """The statement: the model by its id, the query, and a limit on the rows."""
        return _MODEL + self.body + "LIMIT $row_limit\n"

    def bind(self, raw: Mapping[str, str | None]) -> dict[str, str | None]:
        """The query's parameters from what a caller sent, each checked. One that is left out, None or empty is None.
        Raises :class:`InvalidParameters`."""
        known = {parameter.name for parameter in self.parameters}
        unknown = sorted(set(raw) - known)
        if unknown:
            raise InvalidParameters(f"{self.name} takes no parameter {', '.join(unknown)}")
        values: dict[str, str | None] = {}
        for parameter in self.parameters:
            given = raw.get(parameter.name)
            if given is None or given == "":
                if parameter.required:
                    raise InvalidParameters(f"{self.name} needs the parameter {parameter.name}")
                values[parameter.name] = None
            else:
                values[parameter.name] = parameter.value_of(given)
        return values


_OF_CLASS = Parameter("class", "Only elements of this IFC class or its subclasses, such as IfcWall", kind="class")


def _plain(tagged: Any) -> tuple[Any, Any]:
    """A value in the graph's tagged JSON as JSON has it, with its IFC type: a list is a list of values, with the type
    its items share or else the type of each. A reference, or what JSON cannot hold, is None."""
    if isinstance(tagged, list):
        items = [_plain(item) for item in tagged]
        types = [kind for _, kind in items]
        first = types[0] if types else None
        return [value for value, _ in items], first if all(kind == first for kind in types) else types
    if isinstance(tagged, dict):
        if "t" in tagged:
            inner = tagged["v"]
            return _plain(inner[0] if len(inner) == 1 else inner)[0], tagged["t"]
        if "e" in tagged:
            return {"T": True, "F": False}.get(tagged["e"], tagged["e"]), None
        return tagged.get("b"), None
    return tagged, None


def _property_value(row: dict[str, Any]) -> dict[str, Any]:
    """A property's value as JSON has it: tagged JSON, such as a list of typed values, is read."""
    if row.get("type") == TAGGED and isinstance(row.get("value"), str):
        row = {**row}
        row["value"], row["type"] = _plain(json.loads(row["value"]))
    return row


QUERIES: dict[str, NamedQuery] = {
    query.name: query
    for query in (
        NamedQuery(
            "entity",
            "One rooted entity by its GlobalId: its class, every literal attribute, and the instances it refers to and "
            "is referred to by, each by the IFC attribute, STEP id and class, with the GlobalId where it has one.",
            ("global_id", "class", "step_id", "attributes", "references", "referenced_by"),
            """
            MATCH (e:IfcRoot {model_id: m.id})
            WHERE e.GlobalId = $global_id
            OPTIONAL MATCH (e)-[r]->(t:Entity)
            WITH e, collect(CASE WHEN r IS NULL THEN NULL ELSE
                 {attribute: type(r), step_id: t.step_id, global_id: t.GlobalId, class: t.ifc_class} END) AS references
            OPTIONAL MATCH (e)<-[r2]-(s:Entity)
            WITH e, references, collect(CASE WHEN r2 IS NULL THEN NULL ELSE
                 {attribute: type(r2), step_id: s.step_id, global_id: s.GlobalId, class: s.ifc_class} END) AS referenced_by
            RETURN e.GlobalId AS global_id, e.ifc_class AS class, e.step_id AS step_id, properties(e) AS attributes,
                   references, referenced_by
            """,
            (Parameter("global_id", "The GlobalId of a rooted entity, such as a wall or a storey", True, "global_id"),),
        ),
        NamedQuery(
            "element-classes",
            "How many elements the model has of each class.",
            ("class", "count"),
            """
            MATCH (e:IfcElement {model_id: m.id})
            RETURN e.ifc_class AS class, count(e) AS count
            ORDER BY count DESC, class
            """,
        ),
        NamedQuery(
            "elements",
            "The elements of a class, with the spatial structure that contains each.",
            ("global_id", "class", "name", "container"),
            """
            MATCH (e:IfcRoot {model_id: m.id})
            WHERE $class IN labels(e)
            OPTIONAL MATCH (e)<-[:RELATED_ELEMENTS]-(:IfcRelContainedInSpatialStructure)-[:RELATING_STRUCTURE]->(s)
            RETURN e.GlobalId AS global_id, e.ifc_class AS class, e.Name AS name, s.Name AS container
            ORDER BY name, global_id
            """,
            (Parameter("class", "The IFC class, such as IfcWall; its subclasses count too", True, "class"),),
        ),
        NamedQuery(
            "storeys",
            "The building storeys, with their elevation as the file gives it, their height in metres from that or, where "
            "the file leaves it out, from their placement, and how many elements and spaces each holds.",
            ("global_id", "name", "elevation", "elevation_m", "elevation_source", "elements", "spaces"),
            """
            MATCH (s:IfcBuildingStorey {model_id: m.id})
            OPTIONAL MATCH (s)<-[:RELATING_STRUCTURE]-(:IfcRelContainedInSpatialStructure)-[:RELATED_ELEMENTS]->(e)
            WITH s, count(DISTINCT e) AS elements
            OPTIONAL MATCH (s)<-[:RELATING_OBJECT]-(:IfcRelAggregates)-[:RELATED_OBJECTS]->(sp:IfcSpace)
            RETURN s.GlobalId AS global_id, s.Name AS name, s.Elevation AS elevation, s.elevation_m AS elevation_m,
                   s.elevation_source AS elevation_source, elements, count(DISTINCT sp) AS spaces
            ORDER BY elevation_m, name
            """,
        ),
        NamedQuery(
            "spaces",
            "The spaces, with their storey and their net and gross floor areas where the model gives them.",
            ("global_id", "name", "long_name", "storey", "net_floor_area", "gross_floor_area"),
            """
            MATCH (sp:IfcSpace {model_id: m.id})
            OPTIONAL MATCH (sp)<-[:RELATED_OBJECTS]-(:IfcRelAggregates)-[:RELATING_OBJECT]->(s:IfcBuildingStorey)
            OPTIONAL MATCH (sp)<-[:RELATED_OBJECTS]-(:IfcRelDefinesByProperties)-[:RELATING_PROPERTY_DEFINITION]
                  ->(:IfcElementQuantity)-[:QUANTITIES]->(q:IfcQuantityArea)
            WHERE q.Name IN ['NetFloorArea', 'GrossFloorArea']
            WITH sp, s, collect(q) AS areas
            RETURN sp.GlobalId AS global_id, sp.Name AS name, sp.LongName AS long_name, s.Name AS storey,
                   head([a IN areas WHERE a.Name = 'NetFloorArea' | a.AreaValue]) AS net_floor_area,
                   head([a IN areas WHERE a.Name = 'GrossFloorArea' | a.AreaValue]) AS gross_floor_area
            ORDER BY storey, name, global_id
            """,
        ),
        NamedQuery(
            "areas",
            "The net floor area of each storey's spaces, added up; a building's area is the sum of its storeys'.",
            ("storey", "elevation", "elevation_m", "elevation_source", "spaces", "net_floor_area"),
            """
            MATCH (s:IfcBuildingStorey {model_id: m.id})
            OPTIONAL MATCH (s)<-[:RELATING_OBJECT]-(:IfcRelAggregates)-[:RELATED_OBJECTS]->(sp:IfcSpace)
            OPTIONAL MATCH (sp)<-[:RELATED_OBJECTS]-(:IfcRelDefinesByProperties)-[:RELATING_PROPERTY_DEFINITION]
                  ->(:IfcElementQuantity)-[:QUANTITIES]->(q:IfcQuantityArea {Name: 'NetFloorArea'})
            RETURN s.Name AS storey, s.Elevation AS elevation, s.elevation_m AS elevation_m,
                   s.elevation_source AS elevation_source, count(DISTINCT sp) AS spaces,
                   sum(q.AreaValue) AS net_floor_area
            ORDER BY elevation_m, storey
            """,
        ),
        NamedQuery(
            "materials",
            "The materials of each element: a material of its own, or those of its layers, list or constituents.",
            ("global_id", "class", "name", "materials"),
            """
            MATCH (e:IfcElement {model_id: m.id})
            WHERE $class IS NULL OR $class IN labels(e)
            OPTIONAL MATCH (e)<-[:RELATED_OBJECTS]-(:IfcRelAssociatesMaterial)-[:RELATING_MATERIAL]->(r)
            OPTIONAL MATCH (r)-[:FOR_LAYER_SET]->(:IfcMaterialLayerSet)-[:MATERIAL_LAYERS]->(:IfcMaterialLayer)
                  -[:MATERIAL]->(usage:IfcMaterial)
            OPTIONAL MATCH (r)-[:MATERIAL_LAYERS]->(:IfcMaterialLayer)-[:MATERIAL]->(layer:IfcMaterial)
            OPTIONAL MATCH (r)-[:MATERIALS]->(listed:IfcMaterial)
            OPTIONAL MATCH (r)-[:MATERIAL_CONSTITUENTS]->(:IfcMaterialConstituent)-[:MATERIAL]->(part:IfcMaterial)
            WITH e,
                 collect(DISTINCT CASE WHEN 'IfcMaterial' IN labels(r) THEN r.Name END)
                 + collect(DISTINCT usage.Name) + collect(DISTINCT layer.Name)
                 + collect(DISTINCT listed.Name) + collect(DISTINCT part.Name) AS materials
            RETURN e.GlobalId AS global_id, e.ifc_class AS class, e.Name AS name, materials
            ORDER BY name, global_id
            """,
            (_OF_CLASS,),
        ),
        NamedQuery(
            "property",
            "The value of one property of a property set on every object that has it, with the value's IFC type.",
            ("global_id", "class", "name", "value", "type"),
            """
            MATCH (e:IfcObject {model_id: m.id})
            WHERE $class IS NULL OR $class IN labels(e)
            MATCH (e)<-[:RELATED_OBJECTS]-(:IfcRelDefinesByProperties)-[:RELATING_PROPERTY_DEFINITION]
                  ->(:IfcPropertySet {Name: $pset})-[:HAS_PROPERTIES]->(v:IfcPropertySingleValue {Name: $property})
            RETURN e.GlobalId AS global_id, e.ifc_class AS class, e.Name AS name, v.NominalValue AS value,
                   v.NominalValue__type AS type
            ORDER BY name, global_id
            """,
            (
                Parameter("pset", "The property set, such as Pset_WallCommon", True),
                Parameter("property", "The property, such as FireRating", True),
                _OF_CLASS,
            ),
        ),
        NamedQuery(
            "element-properties",
            "Every property of one object by its GlobalId, from its own property sets and from those of its type: the "
            "set, the property, its value and the value's IFC type, and 'occurrence' or 'type' for where it comes "
            "from. An enumerated value and a list value are lists; a property of another kind has neither value nor "
            "type.",
            ("pset", "property", "value", "type", "source"),
            """
            MATCH (e:IfcObject {model_id: m.id})
            WHERE e.GlobalId = $global_id
            OPTIONAL MATCH (e)<-[:RELATED_OBJECTS]-(:IfcRelDefinesByProperties)-[:RELATING_PROPERTY_DEFINITION]
                  ->(own:IfcPropertySet)
            WITH e, collect(DISTINCT own) AS owns
            OPTIONAL MATCH (e)<-[:RELATED_OBJECTS]-(:IfcRelDefinesByType)-[:RELATING_TYPE]->(:IfcTypeObject)
                  -[:HAS_PROPERTY_SETS]->(typed:IfcPropertySet)
            WITH owns, collect(DISTINCT typed) AS typeds
            UNWIND range(0, size(owns) + size(typeds) - 1) AS i
            WITH CASE WHEN i < size(owns) THEN owns[i] ELSE typeds[i - size(owns)] END AS s,
                 CASE WHEN i < size(owns) THEN 'occurrence' ELSE 'type' END AS source
            MATCH (s)-[h:HAS_PROPERTIES]->(p:IfcProperty)
            RETURN s.Name AS pset, p.Name AS property,
                   CASE p.ifc_class WHEN 'IfcPropertySingleValue' THEN p.NominalValue
                        WHEN 'IfcPropertyEnumeratedValue' THEN p.EnumerationValues
                        WHEN 'IfcPropertyListValue' THEN p.ListValues END AS value,
                   CASE p.ifc_class WHEN 'IfcPropertySingleValue' THEN p.NominalValue__type
                        WHEN 'IfcPropertyEnumeratedValue' THEN p.EnumerationValues__type
                        WHEN 'IfcPropertyListValue' THEN p.ListValues__type END AS type,
                   source
            ORDER BY source, pset, s.step_id, h.position
            """,
            (Parameter("global_id", "The GlobalId of an object, such as a wall", True, "global_id"),),
            _property_value,
        ),
        NamedQuery(
            "site",
            "Where the model stands: each site with its latitude, longitude and elevation as IFC has them, the latitude "
            "and longitude in decimal degrees too, and the map projection the model is placed in, where it has one.",
            (
                "global_id",
                "name",
                "ref_latitude",
                "ref_longitude",
                "ref_elevation",
                "latitude",
                "longitude",
                "crs",
                "vertical_datum",
                "eastings",
                "northings",
                "orthogonal_height",
                "x_axis_abscissa",
                "x_axis_ordinate",
                "scale",
            ),
            """
            MATCH (s:IfcSite {model_id: m.id})
            OPTIONAL MATCH (c:IfcMapConversion {model_id: m.id})-[:TARGET_CRS]->(crs)
            WITH s, c, crs,
                 CASE WHEN s.RefLatitude__type IS NULL THEN s.RefLatitude END AS lat,
                 CASE WHEN s.RefLongitude__type IS NULL THEN s.RefLongitude END AS lon
            RETURN s.GlobalId AS global_id, s.Name AS name, s.RefLatitude AS ref_latitude,
                   s.RefLongitude AS ref_longitude, s.RefElevation AS ref_elevation,
                   CASE WHEN lat IS NULL THEN NULL ELSE lat[0] + lat[1] / 60.0 + lat[2] / 3600.0
                        + CASE WHEN size(lat) > 3 THEN lat[3] / 3600000000.0 ELSE 0.0 END END AS latitude,
                   CASE WHEN lon IS NULL THEN NULL ELSE lon[0] + lon[1] / 60.0 + lon[2] / 3600.0
                        + CASE WHEN size(lon) > 3 THEN lon[3] / 3600000000.0 ELSE 0.0 END END AS longitude,
                   crs.Name AS crs, crs.VerticalDatum AS vertical_datum, c.Eastings AS eastings,
                   c.Northings AS northings, c.OrthogonalHeight AS orthogonal_height,
                   c.XAxisAbscissa AS x_axis_abscissa, c.XAxisOrdinate AS x_axis_ordinate, c.Scale AS scale
            ORDER BY name, global_id
            """,
        ),
    )
}


class _Lookup(NamedQuery):
    """A query that answers for a list it is given, and so has no limit on its rows."""

    @property
    def cypher(self) -> str:
        return _MODEL + self.body


_PROPERTY_VALUES = _Lookup(
    "property_values",
    "The value of one property of a property set for the instances with these GlobalIds.",
    ("global_id", "value", "type"),
    """
UNWIND $global_ids AS wanted
MATCH (e:Entity {model_id: m.id, GlobalId: wanted})
OPTIONAL MATCH (e)<-[:RELATED_OBJECTS]-(:IfcRelDefinesByProperties)-[:RELATING_PROPERTY_DEFINITION]
      ->(:IfcPropertySet {Name: $pset})-[:HAS_PROPERTIES]->(v:IfcPropertySingleValue {Name: $property})
RETURN e.GlobalId AS global_id, v.NominalValue AS value, v.NominalValue__type AS type
ORDER BY global_id
""",
)


def catalogue() -> list[dict[str, Any]]:
    """The queries as plain data, for a listing: name, description, parameters and columns."""
    return [
        {
            "name": query.name,
            "description": query.description,
            "parameters": [
                {
                    "name": parameter.name,
                    "description": parameter.description,
                    "required": parameter.required,
                    "kind": parameter.kind,
                }
                for parameter in query.parameters
            ],
            "columns": list(query.columns),
        }
        for query in QUERIES.values()
    ]


def json_value(value: Any) -> Any:
    """A value of the graph as JSON has it: a point is its ``srid`` and coordinates by name, a date or time its ISO
    text, bytes base 64, and a number that is not finite null."""
    if value is None or isinstance(value, bool | int | str):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if hasattr(value, "iso_format"):  # before the sequences: a duration is a tuple
        return value.iso_format()
    if isinstance(value, tuple) and hasattr(value, "srid"):  # so is a point
        return {"srid": value.srid, **dict(zip(("x", "y", "z"), value, strict=False))}
    if isinstance(value, Mapping):
        return {str(key): json_value(item) for key, item in value.items()}
    if isinstance(value, list | tuple | set | frozenset):
        return [json_value(item) for item in value]
    if isinstance(value, bytes | bytearray):
        return base64.b64encode(bytes(value)).decode("ascii")
    return str(value)


async def _read(
    graph: Graph | Backend, query: NamedQuery, params: dict[str, Any], timeout_seconds: float
) -> list[dict[str, Any]]:
    """The rows of a query, asked of the backend for ``graph``."""
    from ifc_db.backends import as_backend  # here, for the backends take NamedQuery and UnknownQuery from this module

    return await as_backend(graph).read(query, params, timeout_seconds=timeout_seconds)


async def run_query(
    graph: Graph | Backend,
    model_id: str,
    name: str,
    parameters: Mapping[str, str | None] | None = None,
    *,
    max_rows: int = MAX_ROWS,
    timeout_seconds: float = TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """Ask a model one of the named queries, in a graph or a backend. Returns ``{"name", "columns", "rows",
    "truncated"}``: the rows are lists in the order of the columns, of JSON values, and ``truncated`` says that there
    were more than ``max_rows`` of them.

    A model that is not there, or not done, has no rows. Raises :class:`UnknownQuery` for a name that is no query, or
    no query in the backend, :class:`InvalidParameters` for parameters that do not fit, and ``TimeoutError`` when the
    time is up."""
    query = QUERIES.get(name)
    if query is None:
        raise UnknownQuery(f"there is no query named {str(name)[:60]!r}")
    if max_rows < 1:
        raise InvalidParameters("max_rows must be at least 1")
    values = query.bind(parameters or {})
    params = {**values, "model_id": model_id, "row_limit": max_rows + 1}
    found = await _read(graph, query, params, timeout_seconds)
    if query.shape is not None:
        found = [query.shape(row) for row in found]
    rows = [[json_value(row.get(column)) for column in query.columns] for row in found[:max_rows]]
    return {"name": query.name, "columns": list(query.columns), "rows": rows, "truncated": len(found) > max_rows}


async def property_values(
    graph: Graph | Backend,
    model_id: str,
    *,
    pset: str,
    property: str,
    global_ids: Iterable[str],
    timeout_seconds: float = TIMEOUT_SECONDS,
) -> list[dict[str, Any]]:
    """The value of one property of a property set for the instances with these GlobalIds, in a graph or a backend: a
    row ``{"global_id", "value", "type"}`` for each that the model has, with ``value`` and ``type`` None where it lacks
    the property, in order of GlobalId. At most :data:`MAX_GLOBAL_IDS` in one call. Raises
    :class:`InvalidParameters`."""
    text = Parameter("pset", ""), Parameter("property", "")
    wanted = sorted({Parameter("global_ids", "", kind="global_id").value_of(global_id) for global_id in global_ids})
    if len(wanted) > MAX_GLOBAL_IDS:
        raise InvalidParameters(f"at most {MAX_GLOBAL_IDS} GlobalIds in one call")
    params = {
        "model_id": model_id,
        "pset": text[0].value_of(pset),
        "property": text[1].value_of(property),
        "global_ids": wanted,
    }
    if not wanted:
        return []
    found = await _read(graph, _PROPERTY_VALUES, params, timeout_seconds)
    return [{key: json_value(row.get(key)) for key in ("global_id", "value", "type")} for row in found]
