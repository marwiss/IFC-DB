# This file was generated with the assistance of an AI coding tool.
"""What a change in the graph needs, on the graph side and without extras.

:func:`referrers` lists what refers to a node, through relationships and from instances kept in blocks, which the
database does not know of: a node with referrers should not be deleted without them, and :func:`delete_nodes` deletes
nodes only when nothing else refers to them. :func:`refresh_inverses` makes the inverse relationships of changed nodes
anew from their forward ones, since a forward relationship that is changed in the graph leaves the inverse one as it was.
Each reads and changes the database through its backend.
"""

from __future__ import annotations

from typing import Any

from ifc_db.backends import Backend, as_backend
from ifc_db.graph import Graph
from ifc_db.inverses import inverses
from ifc_db.paths import attribute_name, block_references
from ifc_db.records import BATCH, Reference
from ifc_db.schema import relationship_type


class StillReferred(ValueError):
    """Something outside the nodes to delete refers to them, so nothing was deleted. ``referrers`` says what."""

    def __init__(self, referrers: list[dict[str, Any]]) -> None:
        listed = ", ".join(f"#{r['step']} to #{r['target']}" for r in referrers[:10])
        super().__init__(f"{len(referrers)} references to what was to be deleted: {listed}")
        self.referrers = referrers


async def _referrers(backend: Backend, model_id: str, steps: list[int]) -> list[dict[str, Any]]:
    """What refers to the instances ``steps``, with the one each refers to as ``target``."""
    wanted = set(steps)
    found: list[dict[str, Any]] = []
    for start in range(0, len(steps), BATCH):
        for reference, source in await backend.references_to(model_id, steps[start : start + BATCH]):
            if reference.position is not None:
                found.append(
                    {
                        "step": reference.a,
                        "ifc_class": source.ifc_class,
                        "position": reference.position,
                        "target": reference.b,
                        "attribute": attribute_name(reference.type),
                    }
                )
    for block_step, refers in await block_references(backend, model_id):
        found.extend({"step": block_step, "in_block": True, "target": t} for t in sorted(refers & wanted))
    return sorted(found, key=lambda r: (r["target"], r["step"], str(r.get("attribute")), str(r.get("position"))))


async def referrers(graph: Graph | Backend, model_id: str, step: int) -> list[dict[str, Any]]:
    """What refers to the instance ``step`` of the model, by STEP id: a node as ``{"step", "ifc_class", "attribute",
    "position"}``, and an instance kept in a block as ``{"step", "in_block": True}``."""
    found = await _referrers(as_backend(graph), model_id, [step])
    return [{key: value for key, value in r.items() if key != "target"} for r in found]


async def delete_nodes(graph: Graph | Backend, model_id: str, steps: list[int]) -> int:
    """Delete the nodes ``steps`` of the model, with their relationships, when nothing else refers to them: no other
    node, and no instance kept in a block, whose reference the database does not know and would point to nothing in the
    written file. Otherwise nothing is deleted, and :class:`StillReferred` lists what refers. An instance kept in a
    block cannot be deleted here. Returns how many nodes went."""
    backend = as_backend(graph)
    wanted = sorted(set(steps))
    found = set()
    for start in range(0, len(wanted), BATCH):
        found.update(head.step for head in await backend.heads(model_id, wanted[start : start + BATCH]))
    if missing := [step for step in wanted if step not in found]:
        raise ValueError(f"the model has no node {', '.join(f'#{s}' for s in missing[:10])}; one in a block cannot go")
    outside = [r for r in await _referrers(backend, model_id, wanted) if r["step"] not in found or r.get("in_block")]
    if outside:
        raise StillReferred(outside)
    for start in range(0, len(wanted), BATCH):
        await backend.delete_nodes(model_id, wanted[start : start + BATCH])
    return len(wanted)


async def refresh_inverses(graph: Graph | Backend, model_id: str, steps: list[int]) -> dict[str, int]:
    """Make the inverse relationships of the nodes ``steps`` anew from their forward relationships, as the import does.

    Call it with the nodes whose forward relationships were changed. Returns how many inverse relationships were removed
    and created."""
    backend = as_backend(graph)
    model = await backend.model(model_id)
    if not model or not model.get("schema"):
        raise ValueError(f"the model {model_id!r} has no schema")
    by_reference: dict[tuple[str, str], list[tuple[str, str]]] = {}
    for declaring, name, referring, attribute in inverses(model["schema"]):
        by_reference.setdefault((referring, attribute), []).append((declaring, name))
    chunks = [steps[start : start + BATCH] for start in range(0, len(steps), BATCH)]
    removed = sum([await backend.delete_inverses_to(model_id, chunk) for chunk in chunks])
    wanted: dict[str, set[tuple[int, int]]] = {}
    for chunk in chunks:
        sources = {head.step: head for head in await backend.heads(model_id, chunk)}
        for reference, target in await backend.references_from(model_id, chunk):
            if reference.position is None:
                continue
            attribute = attribute_name(reference.type)
            for label in sources[reference.a].labels:
                for declaring, name in by_reference.get((label, attribute), ()):
                    if declaring in target.labels:
                        wanted.setdefault(relationship_type(name), set()).add((reference.b, reference.a))
    made = [
        Reference(t, rel_type, a)
        for rel_type, pairs in wanted.items()
        for t, a in sorted(pairs, key=lambda pair: (f"{model_id}:{pair[0]}", f"{model_id}:{pair[1]}"))
    ]
    await backend.add_references(model_id, made)
    return {"removed": removed, "created": len(made)}
