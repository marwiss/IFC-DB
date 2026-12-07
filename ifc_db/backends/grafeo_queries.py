# This file was generated with the assistance of an AI coding tool.
"""The named queries in GQL for Grafeo, by the names of :data:`ifc_db.queries.QUERIES` and ``property_values``.

Each text asks what the catalogue's Cypher asks, in GQL's words: ``NEXT`` where Cypher has ``WITH``,
``collect_list`` for ``collect``, ``||`` between lists and ``FOR`` for ``UNWIND``. A number is a parameter, from
:data:`NUMBERS`, for a literal with a decimal point is an exact DECIMAL in GQL, and the answer would then be one too.
"""

from __future__ import annotations

_MODEL = """
MATCH (m:Model {id: $model_id})
WHERE m.imported_at IS NOT NULL OR m.state = 'done'
"""
_LIMIT = "LIMIT $row_limit\n"

NUMBERS = {"minutes": 60.0, "seconds": 3600.0, "millionths": 3_600_000_000.0, "nothing": 0.0}

_TEXTS = {
    "entity": """
MATCH (e:IfcRoot {model_id: m.id})
WHERE e.GlobalId = $global_id
OPTIONAL MATCH (e)-[r]->(t:Entity)
RETURN e, collect_list(CASE WHEN r IS NULL THEN NULL ELSE
       {attribute: type(r), step_id: t.step_id, global_id: t.GlobalId, class: t.ifc_class} END) AS references
NEXT
OPTIONAL MATCH (e)<-[r2]-(s:Entity)
RETURN e.GlobalId AS global_id, e.ifc_class AS class, e.step_id AS step_id, properties(e) AS attributes, references,
       collect_list(CASE WHEN r2 IS NULL THEN NULL ELSE
       {attribute: type(r2), step_id: s.step_id, global_id: s.GlobalId, class: s.ifc_class} END) AS referenced_by
""",
    "element-classes": """
MATCH (e:IfcElement {model_id: m.id})
RETURN e.ifc_class AS class, count(e) AS count
ORDER BY count DESC, class
""",
    "elements": """
MATCH (e:IfcRoot {model_id: m.id})
WHERE $class IN labels(e)
OPTIONAL MATCH (e)<-[:RELATED_ELEMENTS]-(:IfcRelContainedInSpatialStructure)-[:RELATING_STRUCTURE]->(s)
RETURN e.GlobalId AS global_id, e.ifc_class AS class, e.Name AS name, s.Name AS container
ORDER BY name, global_id
""",
    "storeys": """
MATCH (s:IfcBuildingStorey {model_id: m.id})
OPTIONAL MATCH (s)<-[:RELATING_STRUCTURE]-(:IfcRelContainedInSpatialStructure)-[:RELATED_ELEMENTS]->(e)
RETURN s, count(DISTINCT e) AS elements
NEXT
OPTIONAL MATCH (s)<-[:RELATING_OBJECT]-(:IfcRelAggregates)-[:RELATED_OBJECTS]->(sp:IfcSpace)
RETURN s.GlobalId AS global_id, s.Name AS name, s.Elevation AS elevation, s.elevation_m AS elevation_m,
       s.elevation_source AS elevation_source, elements, count(DISTINCT sp) AS spaces
ORDER BY elevation_m, name
""",
    "spaces": """
MATCH (sp:IfcSpace {model_id: m.id})
OPTIONAL MATCH (sp)<-[:RELATED_OBJECTS]-(:IfcRelAggregates)-[:RELATING_OBJECT]->(s:IfcBuildingStorey)
OPTIONAL MATCH (sp)<-[:RELATED_OBJECTS]-(:IfcRelDefinesByProperties)-[:RELATING_PROPERTY_DEFINITION]
      ->(:IfcElementQuantity)-[:QUANTITIES]->(q:IfcQuantityArea)
WHERE q.Name IN ['NetFloorArea', 'GrossFloorArea']
RETURN sp, s, collect_list(CASE WHEN q.Name = 'NetFloorArea' THEN q.AreaValue END) AS net,
       collect_list(CASE WHEN q.Name = 'GrossFloorArea' THEN q.AreaValue END) AS gross
NEXT
RETURN sp.GlobalId AS global_id, sp.Name AS name, sp.LongName AS long_name, s.Name AS storey,
       net[0] AS net_floor_area, gross[0] AS gross_floor_area
ORDER BY storey, name, global_id
""",
    # GQL sums nothing to null and Cypher to 0, so a storey without spaces gets 0 here as it does there.
    "areas": """
MATCH (s:IfcBuildingStorey {model_id: m.id})
OPTIONAL MATCH (s)<-[:RELATING_OBJECT]-(:IfcRelAggregates)-[:RELATED_OBJECTS]->(sp:IfcSpace)
OPTIONAL MATCH (sp)<-[:RELATED_OBJECTS]-(:IfcRelDefinesByProperties)-[:RELATING_PROPERTY_DEFINITION]
      ->(:IfcElementQuantity)-[:QUANTITIES]->(q:IfcQuantityArea {Name: 'NetFloorArea'})
RETURN s.Name AS storey, s.Elevation AS elevation, s.elevation_m AS elevation_m,
       s.elevation_source AS elevation_source, count(DISTINCT sp) AS spaces,
       coalesce(sum(q.AreaValue), 0) AS net_floor_area
ORDER BY elevation_m, storey
""",
    "materials": """
MATCH (e:IfcElement {model_id: m.id})
WHERE $class IS NULL OR $class IN labels(e)
OPTIONAL MATCH (e)<-[:RELATED_OBJECTS]-(:IfcRelAssociatesMaterial)-[:RELATING_MATERIAL]->(r)
OPTIONAL MATCH (r)-[:FOR_LAYER_SET]->(:IfcMaterialLayerSet)-[:MATERIAL_LAYERS]->(:IfcMaterialLayer)
      -[:MATERIAL]->(usage:IfcMaterial)
OPTIONAL MATCH (r)-[:MATERIAL_LAYERS]->(:IfcMaterialLayer)-[:MATERIAL]->(layer:IfcMaterial)
OPTIONAL MATCH (r)-[:MATERIALS]->(listed:IfcMaterial)
OPTIONAL MATCH (r)-[:MATERIAL_CONSTITUENTS]->(:IfcMaterialConstituent)-[:MATERIAL]->(part:IfcMaterial)
RETURN e, collect_list(DISTINCT CASE WHEN 'IfcMaterial' IN labels(r) THEN r.Name END) AS own,
       collect_list(DISTINCT usage.Name) AS usages, collect_list(DISTINCT layer.Name) AS layers,
       collect_list(DISTINCT listed.Name) AS listed, collect_list(DISTINCT part.Name) AS parts
NEXT
RETURN e.GlobalId AS global_id, e.ifc_class AS class, e.Name AS name,
       own || usages || layers || listed || parts AS materials
ORDER BY name, global_id
""",
    "property": """
MATCH (e:IfcObject {model_id: m.id})
WHERE $class IS NULL OR $class IN labels(e)
MATCH (e)<-[:RELATED_OBJECTS]-(:IfcRelDefinesByProperties)-[:RELATING_PROPERTY_DEFINITION]
      ->(:IfcPropertySet {Name: $pset})-[:HAS_PROPERTIES]->(v:IfcPropertySingleValue {Name: $property})
RETURN e.GlobalId AS global_id, e.ifc_class AS class, e.Name AS name, v.NominalValue AS value,
       v.NominalValue__type AS type
ORDER BY name, global_id
""",
    "element-properties": """
MATCH (e:IfcObject {model_id: m.id})
WHERE e.GlobalId = $global_id
OPTIONAL MATCH (e)<-[:RELATED_OBJECTS]-(:IfcRelDefinesByProperties)-[:RELATING_PROPERTY_DEFINITION]
      ->(own:IfcPropertySet)
RETURN e, collect_list(DISTINCT own) AS owns
NEXT
OPTIONAL MATCH (e)<-[:RELATED_OBJECTS]-(:IfcRelDefinesByType)-[:RELATING_TYPE]->(:IfcTypeObject)
      -[:HAS_PROPERTY_SETS]->(typed:IfcPropertySet)
RETURN owns, collect_list(DISTINCT typed) AS typeds
NEXT
FOR i IN range(0, size(owns) + size(typeds) - 1)
RETURN CASE WHEN i < size(owns) THEN owns[i] ELSE typeds[i - size(owns)] END AS s,
       CASE WHEN i < size(owns) THEN 'occurrence' ELSE 'type' END AS source
NEXT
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
    "site": """
MATCH (s:IfcSite {model_id: m.id})
OPTIONAL MATCH (c:IfcMapConversion {model_id: m.id})-[:TARGET_CRS]->(crs)
RETURN s, c, crs,
       CASE WHEN s.RefLatitude__type IS NULL THEN s.RefLatitude END AS lat,
       CASE WHEN s.RefLongitude__type IS NULL THEN s.RefLongitude END AS lon
NEXT
RETURN s.GlobalId AS global_id, s.Name AS name, s.RefLatitude AS ref_latitude,
       s.RefLongitude AS ref_longitude, s.RefElevation AS ref_elevation,
       CASE WHEN lat IS NULL THEN NULL ELSE lat[0] + lat[1] / $minutes + lat[2] / $seconds
            + CASE WHEN size(lat) > 3 THEN lat[3] / $millionths ELSE $nothing END END AS latitude,
       CASE WHEN lon IS NULL THEN NULL ELSE lon[0] + lon[1] / $minutes + lon[2] / $seconds
            + CASE WHEN size(lon) > 3 THEN lon[3] / $millionths ELSE $nothing END END AS longitude,
       crs.Name AS crs, crs.VerticalDatum AS vertical_datum, c.Eastings AS eastings,
       c.Northings AS northings, c.OrthogonalHeight AS orthogonal_height,
       c.XAxisAbscissa AS x_axis_abscissa, c.XAxisOrdinate AS x_axis_ordinate, c.Scale AS scale
ORDER BY name, global_id
""",
}

GQL = {name: _MODEL + text + _LIMIT for name, text in _TEXTS.items()}
GQL["property_values"] = (
    _MODEL
    + """
FOR wanted IN $global_ids
MATCH (e:Entity {model_id: m.id, GlobalId: wanted})
OPTIONAL MATCH (e)<-[:RELATED_OBJECTS]-(:IfcRelDefinesByProperties)-[:RELATING_PROPERTY_DEFINITION]
      ->(:IfcPropertySet {Name: $pset})-[:HAS_PROPERTIES]->(v:IfcPropertySingleValue {Name: $property})
RETURN e.GlobalId AS global_id, v.NominalValue AS value, v.NominalValue__type AS type
ORDER BY global_id
"""
)
