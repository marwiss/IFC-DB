# This file was generated with the assistance of an AI coding tool.
"""Neo4j and Memgraph: the same statements in portable Cypher, through any graph with ``run``."""

from __future__ import annotations

import asyncio
from collections.abc import Collection, Mapping, Sequence
from typing import Any, ClassVar

from ifc_db.backends.base import Backend, Head, head, kept_steps
from ifc_db.graph import Graph
from ifc_db.queries import NamedQuery
from ifc_db.records import BATCH, Block, NewEntity, Reference
from ifc_db.schema import safe_identifier as _safe

BLOCK_BATCH = 100
# A row of a list of points, built in Cypher, since the records are JSON and the package needs no driver of its own.
_POINT = "CASE size(p) WHEN 2 THEN point({x: p[0], y: p[1]}) ELSE point({x: p[0], y: p[1], z: p[2]}) END"

# Spatial layer
_BOX = ("bbox_min", "bbox_max", "bbox_centre")
_BOXES = ", ".join(f"p.{key} = point({{x: row.{key}[0], y: row.{key}[1], z: row.{key}[2]}})" for key in _BOX)
_OVERLAPPING = (
    "MATCH (a:Entity {model_id: $model}) WHERE a.bbox_centre IS NOT NULL AND NOT a.ifc_class IN $exclude "
    "MATCH (b:Entity) WHERE point.withinBBox(b.bbox_centre, "
    "point({x: a.bbox_min.x - $x, y: a.bbox_min.y - $y, z: a.bbox_min.z - $z}), "
    "point({x: a.bbox_max.x + $x, y: a.bbox_max.y + $y, z: a.bbox_max.z + $z})) "
    "AND b.model_id = $other AND NOT b.ifc_class IN $exclude AND ($other <> $model OR a.step_id < b.step_id) "
    "AND a.bbox_min.x <= b.bbox_max.x + $c AND b.bbox_min.x <= a.bbox_max.x + $c "
    "AND a.bbox_min.y <= b.bbox_max.y + $c AND b.bbox_min.y <= a.bbox_max.y + $c "
    "AND a.bbox_min.z <= b.bbox_max.z + $c AND b.bbox_min.z <= a.bbox_max.z + $c "
    "RETURN a.step_id AS step, a.GlobalId AS global_id, a.ifc_class AS ifc_class, b.step_id AS other_step, "
    "b.GlobalId AS other_global_id, b.ifc_class AS other_ifc_class ORDER BY step, other_step"
)


class CypherBackend(Backend):
    """A graph that takes Cypher: Neo4j, Memgraph, or a program's own graph with the same ``run``."""

    name: ClassVar[str] = "cypher"

    def __init__(self, graph: Graph) -> None:
        self.graph = graph

    async def model(self, model_id: str) -> dict[str, Any] | None:
        rows = await self.graph.run("MATCH (m:Model {id: $id}) RETURN properties(m) AS properties", id=model_id)
        return rows[0]["properties"] if rows else None

    async def models(self) -> list[dict[str, Any]]:
        return await self.graph.run(
            "MATCH (m:Model) RETURN m.id AS id, m.imported_at AS imported_at, m.state AS state ORDER BY id"
        )

    async def start_import(self, model_id: str, form_version: int) -> None:
        await self.graph.run(
            "MERGE (m:Model {id: $model_id}) SET m.format = 'step', m.form_version = $form REMOVE m.imported_at",
            model_id=model_id,
            form=form_version,
        )

    async def set_facts(self, model_id: str, facts: Mapping[str, Any]) -> None:
        await self.graph.run("MATCH (m:Model {id: $model_id}) SET m += $facts", model_id=model_id, facts=dict(facts))

    async def add_entities(self, model_id: str, entities: Sequence[NewEntity]) -> None:
        """One statement for each set of labels and of properties that are lists of points."""
        groups: dict[tuple[tuple[str, ...], tuple[str, ...]], list[dict[str, Any]]] = {}
        for entity in entities:
            labels = tuple(_safe(label) for label in entity.labels)
            groups.setdefault((labels, tuple(sorted(entity.points))), []).append(
                {"id": f"{model_id}:{entity.step}", "step": entity.step, "props": entity.props, "points": entity.points}
            )
        for (labels, point_keys), rows in groups.items():
            label_clause = ":".join(["Entity", *labels])
            points = "".join(
                f", n.{_safe(key)} = [p IN row.points.{_safe(key)} | " + _POINT + "]" for key in point_keys
            )
            # The node is new, so adding the properties gives what replacing them would, and no database then has to
            # take the rest of the clause in a given order: one that replaced last left the node without its id.
            await self.graph.run(
                f"UNWIND $rows AS row CREATE (n:{label_clause}) SET n += row.props, n.id = row.id, "
                f"n.step_id = row.step, n.model_id = $model_id{points}",
                rows=rows,
                model_id=model_id,
            )

    async def add_blocks(self, model_id: str, blocks: Sequence[Block]) -> None:
        if blocks:
            await self.graph.run(
                """
                MATCH (m:Model {id: $model_id})
                UNWIND $rows AS row
                CREATE (m)-[:HAS_STEP_BLOCK]->(:StepBlock {
                    id: $model_id + ':' + toString(row.first), first_step: row.first, instances: row.instances,
                    text: row.text
                })
                """,
                model_id=model_id,
                rows=[{"first": block.first, "instances": block.instances, "text": block.text} for block in blocks],
            )

    async def add_references(self, model_id: str, references: Sequence[Reference]) -> None:
        """One statement for each type of relationship, with its position or, for an inverse one, without."""
        groups: dict[tuple[str, bool], list[dict[str, Any]]] = {}
        for reference in references:
            row: dict[str, Any] = {"a": f"{model_id}:{reference.a}", "b": f"{model_id}:{reference.b}"}
            if reference.position is not None:
                row["position"] = reference.position
            groups.setdefault((reference.type, reference.position is not None), []).append(row)
        for (rel_type, positioned), rows in groups.items():
            relationship = f"{_safe(rel_type)} {{position: row.position}}" if positioned else _safe(rel_type)
            await self.graph.run(
                f"UNWIND $rows AS row MATCH (a:Entity {{id: row.a}}), (b:Entity {{id: row.b}}) "
                f"CREATE (a)-[:{relationship}]->(b)",
                rows=rows,
            )

    async def link_project(self, model_id: str) -> None:
        await self.graph.run(
            """
            MATCH (m:Model {id: $model_id}), (p:Entity:IfcProject {model_id: $model_id})
            MERGE (m)-[:HAS_PROJECT]->(p)
            """,
            model_id=model_id,
        )

    async def steps(self, model_id: str) -> list[int]:
        rows = await self.graph.run("MATCH (n:Entity {model_id: $id}) RETURN n.step_id AS step", id=model_id)
        return [row["step"] for row in rows]

    async def entity_page(self, model_id: str, steps: Sequence[int]) -> list[tuple[int, dict[str, Any], list[Any]]]:
        rows = await self.graph.run(
            """
            UNWIND $ids AS node_id
            MATCH (n:Entity {id: node_id})
            OPTIONAL MATCH (n)-[r]->(t:Entity)
            WHERE r.position IS NOT NULL
            WITH n, CASE WHEN r IS NULL THEN NULL ELSE [type(r), r.position, t.step_id] END AS reference
            RETURN n.step_id AS step, properties(n) AS props, collect(reference) AS references
            """,
            ids=[f"{model_id}:{step}" for step in steps],
        )
        return [(row["step"], row["props"], row["references"]) for row in rows]

    async def block_sizes(self, model_id: str) -> dict[int, int]:
        rows = await self.graph.run(
            """
            MATCH (:Model {id: $id})-[:HAS_STEP_BLOCK]->(b:StepBlock)
            RETURN b.id AS id, b.first_step AS first, b.instances AS instances
            """,
            id=model_id,
        )
        return {row["first"]: row["instances"] for row in rows}

    async def block_text(self, model_id: str, first: int) -> str:
        found = await self.graph.run("MATCH (b:StepBlock {id: $id}) RETURN b.text AS text", id=f"{model_id}:{first}")
        return found[0]["text"]

    async def delete_blocks(self, model_id: str) -> None:
        """A few at a time, for each holds a lot of text."""
        while True:
            rows = await self.graph.run(
                """
                MATCH (:Model {id: $model_id})-[:HAS_STEP_BLOCK]->(b:StepBlock)
                WITH b LIMIT $batch DETACH DELETE b RETURN count(*) AS n
                """,
                model_id=model_id,
                batch=BLOCK_BATCH,
            )
            if not rows or int(rows[0]["n"]) < BLOCK_BATCH:
                return

    async def delete_entities(self, model_id: str) -> int:
        deleted = 0
        while True:
            rows = await self.graph.run(
                "MATCH (n:Entity {model_id: $model_id}) WITH n LIMIT $batch DETACH DELETE n RETURN count(*) AS n",
                model_id=model_id,
                batch=BATCH,
            )
            count = int(rows[0]["n"]) if rows else 0
            deleted += count
            if count < BATCH:
                return deleted

    async def delete_record(self, model_id: str, *, keep: bool) -> None:
        if keep:
            await self.graph.run("MATCH (m:Model {id: $model_id}) REMOVE m.imported_at", model_id=model_id)
        else:
            await self.graph.run(
                "MATCH (m:Model {id: $model_id}) WHERE coalesce(m.format, 'step') = 'step' DETACH DELETE m",
                model_id=model_id,
            )

    # Spatial layer: the boxes as 3D points, with a point index on bbox_centre

    async def count_products(self, model_id: str, products: Sequence[Mapping[str, Any]]) -> int:
        found = 0
        for start in range(0, len(products), BATCH):
            answer = await self.graph.run(
                "UNWIND $rows AS row MATCH (p:Entity {id: row.id}) WHERE p.GlobalId = row.global_id "
                "RETURN count(p) AS n",
                rows=[
                    {"id": f"{model_id}:{p['step']}", "global_id": p["global_id"]}
                    for p in products[start : start + BATCH]
                ],
            )
            found += int(answer[0]["n"]) if answer else 0
        return found

    async def clear_spatial(self, model_id: str) -> None:
        while True:
            answer = await self.graph.run(
                "MATCH (p:Entity {model_id: $id}) WHERE p.bbox_centre IS NOT NULL OR p.mesh_faces IS NOT NULL "
                "WITH p LIMIT $batch REMOVE p.bbox_min, p.bbox_max, p.bbox_centre, p.mesh_points, p.mesh_faces "
                "RETURN count(*) AS n",
                id=model_id,
                batch=BATCH,
            )
            if not answer or int(answer[0]["n"]) < BATCH:
                return

    async def set_boxes(self, model_id: str, boxes: Sequence[Mapping[str, Any]]) -> None:
        for start in range(0, len(boxes), BATCH):
            await self.graph.run(
                f"UNWIND $rows AS row MATCH (p:Entity {{id: row.id}}) SET {_BOXES}",
                rows=[
                    {"id": f"{model_id}:{box['step']}", **{key: box[key] for key in _BOX}}
                    for box in boxes[start : start + BATCH]
                ],
            )

    async def set_meshes(self, model_id: str, meshes: Sequence[Mapping[str, Any]]) -> None:
        await self.graph.run(
            "UNWIND $rows AS row MATCH (p:Entity {id: row.id}) "
            "SET p.mesh_points = [v IN row.points | point({x: v[0], y: v[1], z: v[2]})], p.mesh_faces = row.faces",
            rows=[
                {"id": f"{model_id}:{mesh['step']}", "points": mesh["points"], "faces": mesh["faces"]}
                for mesh in meshes
            ],
        )

    async def refresh_indexes(self) -> None:
        """Neo4j keeps its point index up to date."""

    async def overlapping_boxes(
        self, model_id: str, other_model_id: str, *, clearance: float, exclude: Sequence[str]
    ) -> list[dict[str, Any]]:
        """The point index on ``bbox_centre`` finds each product's candidates: a box that overlaps another has its
        centre within the other's box widened by half the largest box of the model."""
        rows = await self.graph.run(
            "MATCH (b:Entity {model_id: $other}) WHERE b.bbox_centre IS NOT NULL AND NOT b.ifc_class IN $exclude "
            "RETURN max(b.bbox_max.x - b.bbox_min.x) AS x, max(b.bbox_max.y - b.bbox_min.y) AS y, "
            "max(b.bbox_max.z - b.bbox_min.z) AS z",
            other=other_model_id,
            exclude=list(exclude),
        )
        if not rows or rows[0]["x"] is None:
            return []
        reach = {axis: rows[0][axis] / 2 + clearance + 1e-6 for axis in "xyz"}
        return await self.graph.run(
            _OVERLAPPING, model=model_id, other=other_model_id, exclude=list(exclude), c=float(clearance), **reach
        )

    # Taking a model out a little at a time

    async def delete_some(self, model_id: str, limit: int) -> int:
        for query in (
            "MATCH (:Model {id: $model_id})-[:HAS_STEP_BLOCK]->(n:StepBlock) WITH n LIMIT $limit DETACH DELETE n "
            "RETURN count(*) AS n",
            "MATCH (n:Entity {model_id: $model_id}) WITH n LIMIT $limit DETACH DELETE n RETURN count(*) AS n",
        ):
            rows = await self.graph.run(query, model_id=model_id, limit=limit)
            if count := int(rows[0]["n"]) if rows else 0:
                return count
        return 0

    # Named queries

    def has_query(self, query: NamedQuery) -> bool:
        """Every query has one, for the catalogue's texts are Cypher."""
        return True

    async def read(
        self, query: NamedQuery, params: Mapping[str, Any], *, timeout_seconds: float
    ) -> list[dict[str, Any]]:
        """The query's :attr:`~ifc_db.queries.NamedQuery.cypher`: the model by its id, the query and a limit on the
        rows. A graph that can do better than the caller's own clock, such as telling the server to stop the
        statement, offers ``read_rows(statement, params, timeout_seconds=...)``; it is used when it is there."""
        read_rows = getattr(self.graph, "read_rows", None)
        if read_rows is not None:
            return await read_rows(query.cypher, dict(params), timeout_seconds=timeout_seconds)
        return await asyncio.wait_for(self.graph.run(query.cypher, **params), timeout_seconds)

    # Paths and inverses

    async def heads(self, model_id: str, steps: Sequence[int] | None = None) -> list[Head]:
        if steps is None:
            rows = await self.graph.run(f"MATCH (n:Entity {{model_id: $model_id}}) RETURN {_HEAD}", model_id=model_id)
        else:
            rows = await self.graph.run(
                f"UNWIND $ids AS node_id MATCH (n:Entity {{id: node_id}}) RETURN {_HEAD}",
                ids=[f"{model_id}:{step}" for step in steps],
            )
        return [head(row) for row in rows]

    async def heads_by_global_id(self, model_id: str, global_id: str) -> list[Head]:
        rows = await self.graph.run(
            f"MATCH (n:Entity {{model_id: $model_id, GlobalId: $global_id}}) RETURN {_HEAD}",
            model_id=model_id,
            global_id=global_id,
        )
        return [head(row) for row in rows]

    async def references_from(
        self, model_id: str, steps: Sequence[int], types: Collection[str] | None = None
    ) -> list[tuple[Reference, Head]]:
        rows = await self.graph.run(
            "UNWIND $ids AS node_id MATCH (a:Entity {id: node_id})-[r]->(n:Entity) WHERE n.model_id = $model_id "
            + ("AND type(r) IN $types " if types is not None else "")
            + f"RETURN a.step_id AS a, type(r) AS type, r.position AS position, {_HEAD}",
            ids=[f"{model_id}:{step}" for step in steps],
            model_id=model_id,
            types=sorted(types or ()),
        )
        return [(Reference(row["a"], row["type"], row["step"], row["position"]), head(row)) for row in rows]

    async def references_to(self, model_id: str, steps: Sequence[int]) -> list[tuple[Reference, Head]]:
        rows = await self.graph.run(
            "UNWIND $ids AS node_id MATCH (n:Entity)-[r]->(b:Entity {id: node_id}) WHERE n.model_id = $model_id "
            f"RETURN b.step_id AS b, type(r) AS type, r.position AS position, {_HEAD}",
            ids=[f"{model_id}:{step}" for step in steps],
            model_id=model_id,
        )
        return [(Reference(row["step"], row["type"], row["b"], row["position"]), head(row)) for row in rows]

    async def edges(self, model_id: str) -> list[tuple[int, int]]:
        rows = await self.graph.run(
            "MATCH (a:Entity {model_id: $model_id})-[]->(b:Entity) WHERE b.model_id = $model_id "
            "RETURN a.step_id AS a, b.step_id AS b",
            model_id=model_id,
        )
        return [(row["a"], row["b"]) for row in rows]

    async def into_blocks(self, model_id: str, label: str | None = None) -> list[tuple[Head, dict[str, Any]]]:
        labels = ":".join(["Entity", *([_safe(label)] if label is not None else [])])
        rows = await self.graph.run(
            f"MATCH (n:{labels} {{model_id: $model_id}}) WHERE any(k IN keys(n) WHERE k ENDS WITH '__step') "
            f"RETURN {_HEAD}, properties(n) AS props",
            model_id=model_id,
        )
        return [(head(row), kept_steps(row["props"])) for row in rows]

    async def delete_nodes(self, model_id: str, steps: Sequence[int]) -> None:
        await self.graph.run(
            "UNWIND $ids AS id MATCH (n:Entity {id: id}) DETACH DELETE n", ids=[f"{model_id}:{step}" for step in steps]
        )

    async def delete_inverses_to(self, model_id: str, steps: Sequence[int]) -> int:
        rows = await self.graph.run(
            "UNWIND $ids AS node_id MATCH (:Entity)-[r]->(a:Entity {id: node_id}) WHERE r.position IS NULL "
            "DELETE r RETURN count(*) AS n",
            ids=[f"{model_id}:{step}" for step in steps],
        )
        return int(rows[0]["n"]) if rows else 0


# Paths and inverses: the columns of a Head of the node n.
_HEAD = "n.step_id AS step, n.ifc_class AS ifc_class, labels(n) AS labels, n.GlobalId AS global_id"
