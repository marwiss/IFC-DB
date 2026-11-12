# This file was generated with the assistance of an AI coding tool.
"""Naming an instance by a GlobalId and a path, and finding it again, in the graph and without extras.

A path starts at the nearest instance with a GlobalId and follows IFC's attribute names and list positions, forward
through explicit attributes and backward through inverse ones, which IFC names too:
``Representation.Representations[0].Items[0].StyledByItem[0].Styles[0]`` is a wall's colour. A name on a class is
either forward or inverse, never both, so every path leads to one node or to an error. A list has an order; an inverse
set has none, so its members are ordered by their content, never by STEP id; only members whose content is the same,
and which are alike for that reason, fall back on it. A forward ``[0]`` may be left out: ``Items`` is ``Items[0]``.
A path follows the graph. In the skeleton form it can reach an instance kept in a block and go on only backwards from
it, through the few inverse attributes a node can stand in for such an instance (``_FROM_BLOCK``), as from a mesh to
its ``StyledByItem``; the referring node keeps the instance's STEP id in ``<attribute>__step``.

:func:`unreachable` lists the nodes that no path reaches, which only their STEP id names.
:func:`resolve` follows a path to a node of a model. :func:`canonical_path` gives a node the one path it is named by
when several reach it: the shortest, forward steps before inverse ones, the attribute names in alphabetical order, the
lowest position, and the lowest GlobalId. Any path that reaches a node resolves to it; the canonical one is for naming.
The searches read the database through its backend, a whole frontier at a time, and order the members of an inverse
set by content only when the path depends on their order.
"""

from __future__ import annotations

import functools
import json
import re
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass
from typing import Any, TypeVar

from ifc_db.backends import Backend, as_backend
from ifc_db.backends.base import Head
from ifc_db.exporter import PAGE
from ifc_db.graph import Graph
from ifc_db.lossless import STEP_SUFFIX, decode_block
from ifc_db.records import BATCH, Reference
from ifc_db.schema import relationship_type
from ifc_db.step import statements_of

MAX_STEPS = 32  # a path longer than this is refused; the longest canonical path measured was 11 steps
_STEP = re.compile(r"^([A-Za-z][A-Za-z0-9_]*)((?:\[\d+\])*)$")
_INDEX = re.compile(r"\[(\d+)\]")
_LITERAL_FIRST = re.compile(r"^[A-Z_]")
_REFERENCE = re.compile(rb"#(\d+)")
_CONTENT_DEPTH = 3
# IFC attribute names that the relationship type's words do not give back by capitalising each word. Verified against
# IFC2X3, IFC4 and IFC4X3 in the tests; the three names that two attributes share (ID, URLReference, DeltaTConstant) are
# literal attributes, which no path steps through.
_NAMES = {
    relationship_type(name): name
    for name in (
        "ActionID", "AssetID", "CO2Content", "COContent", "DeltaTY", "DeltaTZ", "DeltaT_Y", "DeltaT_Z",
        "MomentOfInertiaYZ", "PHLevel", "PermitID", "ProcedureID", "RequestID", "RotationalDisplacementRX",
        "RotationalDisplacementRY", "RotationalDisplacementRZ", "SourceCRS", "TargetCRS",
    )
}  # fmt: skip


# An inverse step that starts at an instance kept in a block: the class and the attribute by which a node refers to it.
# These are the inverse attributes of the classes kept in blocks whose referring class can be a node; verified against
# IFC2X3, IFC4 and IFC4X3 in the tests.
_FROM_BLOCK = {
    "StyledByItem": ("IfcStyledItem", "Item"),
    "LayerAssignment": ("IfcPresentationLayerAssignment", "AssignedItems"),
    "LayerAssignments": ("IfcPresentationLayerAssignment", "AssignedItems"),
    "HasColours": ("IfcIndexedColourMap", "MappedTo"),
    "HasTextures": ("IfcIndexedTextureMap", "MappedTo"),
    "ToFaceSet": ("IfcPolygonalFaceSet", "Faces"),
    "HasTextureMaps": ("IfcTextureMap", "MappedTo"),
    "HasTexCoords": ("IfcTextureCoordinateIndices", "TexCoordsOf"),
    "AnnotatedSurface": ("IfcAnnotationSurface", "TextureCoordinates"),
}
_STANDING = frozenset(label for label, _attribute in _FROM_BLOCK.values())


def _inverse_name(label: str, attribute: str, schema: str) -> str | None:
    """The inverse a node of ``label`` stands in through ``attribute`` for the instance in a block it refers to."""
    names = [name for name, pair in _FROM_BLOCK.items() if pair == (label, attribute)]
    if len(names) > 1:  # the layers: plural in IFC2X3, singular since
        return "LayerAssignments" if schema.upper().startswith("IFC2X3") else "LayerAssignment"
    return names[0] if names else None


class PathError(ValueError):
    """The path does not lead to one node of the model."""


@dataclass(frozen=True)
class Step:
    """One step of a path: an attribute name and its positions, ``()`` for a single reference."""

    name: str
    positions: tuple[int, ...]

    def __str__(self) -> str:
        return self.name + "".join(f"[{p}]" for p in self.positions)


def parse(path: str) -> tuple[Step, ...]:
    """The steps of ``path``, which is attribute names with positions, joined by dots, or empty for the instance itself."""
    if path == "":
        return ()
    steps = []
    for text in path.split("."):
        match = _STEP.match(text)
        if not match:
            raise PathError(f"{text!r} is not an attribute name with positions")
        steps.append(Step(match.group(1), tuple(int(i) for i in _INDEX.findall(match.group(2)))))
    if len(steps) > MAX_STEPS:
        raise PathError(f"the path has more than {MAX_STEPS} steps")
    return tuple(steps)


def attribute_name(rel_type: str) -> str:
    """The IFC attribute name a relationship type was made from."""
    return _NAMES.get(rel_type) or "".join(part.capitalize() for part in rel_type.split("_"))


def _position_of(value: Any) -> tuple[int, ...]:
    if value is None:
        return ()
    if isinstance(value, list):
        return tuple(int(v) for v in value)
    return (int(value),)


def _chunks(steps: Sequence[int], size: int) -> list[Sequence[int]]:
    return [steps[start : start + size] for start in range(0, len(steps), size)]


_T = TypeVar("_T")
# An inverse set, whose members are ordered by content: (False, a node, the relationship type of the set), or (True,
# an instance kept in a block, the name of the inverse attribute).
Group = tuple[bool, int, str]


class _Later(Exception):
    """A comparison needs the position of an inverse step, and the members of its set are not ordered yet."""

    def __init__(self, group: Group) -> None:
        super().__init__(group)
        self.group = group


@functools.total_ordering
class _Position:
    """The position of an inverse step, ordered only when a comparison or the path needs it: where ``target`` stands
    among the members of ``group``, in the order of their content."""

    def __init__(self, orders: dict[Group, list[int]], group: Group, target: int) -> None:
        self.orders, self.group, self.target = orders, group, target

    def value(self) -> tuple[int, ...]:
        ordered = self.orders.get(self.group)
        if ordered is None:
            raise _Later(self.group)
        return (ordered.index(self.target),)

    def __eq__(self, other: object) -> bool:
        return isinstance(other, _Position) and self.value() == other.value()

    def __lt__(self, other: _Position) -> bool:
        return self.value() < other.value()


class _Reader:
    """What a search reads of a model, each thing once: the heads of nodes, their properties and references as far as
    their content goes, the nodes that keep STEP ids of instances in blocks, and inverse sets in the order of content."""

    def __init__(self, backend: Backend, model_id: str) -> None:
        self.backend, self.model_id = backend, model_id
        self.heads: dict[int, Head] = {}
        self.pages: dict[int, tuple[dict[str, Any], list[Any]]] = {}
        self.keys: dict[int, str] = {}
        self.kept: dict[str | None, list[tuple[Head, dict[str, Any]]]] = {}
        self.orders: dict[Group, list[int]] = {}

    async def heads_for(self, steps: Sequence[int]) -> list[Head]:
        missing = [step for step in steps if step not in self.heads]
        for chunk in _chunks(missing, BATCH):
            self.heads.update((found.step, found) for found in await self.backend.heads(self.model_id, chunk))
        return [self.heads[step] for step in steps if step in self.heads]

    async def references_to(self, steps: Sequence[int]) -> list[tuple[Reference, Head]]:
        found: list[tuple[Reference, Head]] = []
        for chunk in _chunks(steps, BATCH):
            found += await self.backend.references_to(self.model_id, chunk)
        self.heads.update((source.step, source) for _reference, source in found)
        return found

    async def references_from(self, steps: Sequence[int], types: Collection[str]) -> list[tuple[Reference, Head]]:
        found: list[tuple[Reference, Head]] = []
        for chunk in _chunks(steps, BATCH):
            found += await self.backend.references_from(self.model_id, chunk, types)
        return found

    async def into_blocks(self, label: str | None) -> list[tuple[Head, dict[str, Any]]]:
        if label not in self.kept:
            self.kept[label] = await self.backend.into_blocks(self.model_id, label)
            self.heads.update((node.step, node) for node, _kept in self.kept[label])
        return self.kept[label]

    async def read(self, steps: Collection[int], depth: int = _CONTENT_DEPTH) -> None:
        """The properties and references of these nodes, and of the nodes they refer to, ``depth`` steps on."""
        level = set(steps)
        for _ in range(depth + 1):
            for chunk in _chunks(sorted(level - self.pages.keys()), PAGE):
                for step, props, references in await self.backend.entity_page(self.model_id, chunk):
                    self.pages[step] = (props, references)
            level = {reference[2] for step in level if step in self.pages for reference in self.pages[step][1]}

    async def order(self, steps: list[int]) -> list[int]:
        """``steps`` in the order of their content, so that the order owes nothing to STEP ids."""
        await self.read(steps)
        for step in steps:
            if step not in self.keys:
                content = self._content(step, _CONTENT_DEPTH, frozenset())
                self.keys[step] = json.dumps(content, sort_keys=True, default=str)
        return [
            step for _key, _id, step in sorted((self.keys[step], f"{self.model_id}:{step}", step) for step in steps)
        ]

    def _content(self, step: int, depth: int, seen: frozenset[int]) -> Any:
        """What a node says, without its STEP id: its literal attributes and, to a depth, what it refers to."""
        if step not in self.pages:
            return None
        props, references = self.pages[step]
        content: list[Any] = [
            {key: value for key, value in props.items() if _LITERAL_FIRST.match(key) and not key.endswith(STEP_SUFFIX)}
        ]
        if depth > 0 and step not in seen:
            for kind, position, target in sorted(references, key=lambda ref: (ref[0], _position_of(ref[1]))):
                content.append([kind, _position_of(position), self._content(target, depth - 1, seen | {step})])
        return content

    async def place(self, group: Group) -> None:
        """Order the members of an inverse set by their content."""
        in_block, step, name = group
        if in_block:
            members = [node.step for node in await _referring_from_block(self, step, name)]
        else:
            members = [reference.b for reference, _target in await self.references_from([step], (name,))]
        self.orders[group] = await self.order(members)

    async def settle(self, compute: Callable[..., _T], *args: Any) -> _T:
        """What ``compute`` gives, once the inverse sets whose order it compares are ordered."""
        while True:
            try:
                return compute(*args)
            except _Later as later:
                await self.place(later.group)


async def resolve(graph: Graph | Backend, model_id: str, global_id: str, path: str) -> dict[str, Any]:
    """The node that ``path`` from the instance ``global_id`` leads to, as ``{"id", "step", "ifc_class"}``.

    A path that ends in an instance kept in a block gives ``{"step", "in_block": True}``, since that instance is no
    node. Anything else that does not lead to one node is a :class:`PathError`."""
    steps = parse(path)
    reader = _Reader(as_backend(graph), model_id)
    starts = await reader.backend.heads_by_global_id(model_id, global_id)
    if not starts:
        raise PathError(f"no instance of the model has the GlobalId {global_id!r}")
    if len(starts) > 1:
        raise PathError(f"{len(starts)} instances of the model have the GlobalId {global_id!r}")
    current: Head | int = starts[0]
    for number, step in enumerate(steps, 1):
        where = f"step {number}, {step}"
        if isinstance(current, int):
            current = await _from_block(reader, current, step, where)
            continue
        node = current
        rows = await reader.references_from([node.step], (relationship_type(step.name),))
        wanted = step.positions or (0,)
        if rows and all(reference.position is None for reference, _target in rows):  # inverse: a set, by content
            current = await _member(reader, [target for _reference, target in rows], wanted, step, where)
            continue
        found = [target for reference, target in rows if _position_of(reference.position) == wanted]
        if len(found) == 1:
            current = found[0]
            continue
        # Not a node at that position: perhaps an instance kept in a block, whose STEP id the node keeps.
        await reader.read([node.step], 0)
        kept = reader.pages[node.step][0].get(step.name + STEP_SUFFIX) if node.step in reader.pages else None
        if kept is None:
            if rows:
                raise PathError(f"{where}: {step.name} has no position {list(wanted)}")
            raise PathError(f"{where}: {node.ifc_class} has no reference {step.name}")
        positions = step.positions or ((0,) if isinstance(kept, list) else ())  # a forward [0] is the default
        for position in positions:
            if not isinstance(kept, list) or position >= len(kept):
                raise PathError(f"{where}: {step.name} has no position {list(positions)}")
            kept = kept[position]
        if not isinstance(kept, int):
            raise PathError(f"{where}: {step.name} has no position {list(positions)}")
        current = kept
    if isinstance(current, int):
        return {"step": current, "in_block": True}
    return {"id": f"{model_id}:{current.step}", "step": current.step, "ifc_class": current.ifc_class}


async def _member(reader: _Reader, members: list[Head], wanted: tuple[int, ...], step: Step, where: str) -> Head:
    ordered = await reader.order([member.step for member in members])
    if len(wanted) != 1 or wanted[0] >= len(ordered):
        raise PathError(f"{where}: {step.name} has {len(ordered)} members, no position {list(wanted)}")
    return next(member for member in members if member.step == ordered[wanted[0]])


async def _referring_from_block(reader: _Reader, block_step: int, name: str) -> list[Head]:
    """The nodes that stand in the inverse ``name`` of the instance ``block_step``, kept in a block."""
    label, attribute = _FROM_BLOCK[name]
    found = []
    for node, kept in await reader.into_blocks(label):
        refs = kept.get(attribute + STEP_SUFFIX)
        if refs == block_step or (isinstance(refs, list) and block_step in refs):
            found.append(node)
    return found


async def _from_block(reader: _Reader, block_step: int, step: Step, where: str) -> Head:
    if step.name not in _FROM_BLOCK:
        raise PathError(f"{where}: #{block_step} is kept in a block, and a path goes on from it only backwards")
    members = await _referring_from_block(reader, block_step, step.name)
    if not members:
        raise PathError(f"{where}: #{block_step}, kept in a block, has no {step.name}")
    return await _member(reader, members, step.positions or (0,), step, where)


# What a search goes through: (False, the STEP id of a node), or (True, the STEP id of an instance kept in a block).
Item = tuple[bool, int]
Positions = tuple[int, ...] | _Position
# The step from a source to an item: (source, its GlobalId, inverse, attribute name, positions, item).
Referrer = tuple[Item, str | None, bool, str, Positions, Item]
_Best = dict[Item, tuple[tuple[Any, ...], list[tuple[str, Positions]]]]


async def canonical_path(graph: Graph | Backend, model_id: str, step: int) -> dict[str, Any]:
    """The path the instance ``step`` of the model is named by: ``{"global_id", "path"}``.

    The shortest from an instance with a GlobalId, forward steps before inverse ones, the attribute names in
    alphabetical order, the lowest position and the lowest GlobalId. The search goes through instances kept in blocks as
    :func:`resolve` does. An instance that no GlobalId reaches, within ``MAX_STEPS`` steps, is a :class:`PathError`:
    only its STEP id names it."""
    reader = _Reader(as_backend(graph), model_id)
    found = await reader.heads_for([step])
    if found and found[0].global_id is not None:
        return {"global_id": found[0].global_id, "path": ""}
    model = await reader.backend.model(model_id)
    schema = (model or {}).get("schema") or ""
    start: Item = (not found, step)  # a node, or an instance kept in a block
    # Breadth first, backwards: who refers to the frontier, until someone has a GlobalId.
    best: _Best = {start: ((), [])}
    frontier = [start]
    for _ in range(MAX_STEPS):
        referrers = await _referrers(reader, schema, frontier)
        rooted, onward = await reader.settle(_level, referrers, best)
        if rooted is not None:
            _key, global_id, path = rooted
            return {"global_id": global_id, "path": await reader.settle(_written, path)}
        if not onward:
            break
        best.update(onward)
        frontier = list(onward)
    if not found:
        raise PathError(f"the model has no node #{step}, and no GlobalId reaches it through a block")
    raise PathError(f"no GlobalId reaches #{step}; only its STEP id names it")


def _level(referrers: list[Referrer], best: _Best) -> tuple[tuple[Any, ...] | None, _Best]:
    """The best path from a GlobalId in this level of the search, if there is one, and the best way on from each source
    not reached before."""
    rooted: tuple[Any, ...] | None = None
    onward: _Best = {}
    for source, global_id, inverse, name, positions, item in referrers:
        tail_key, tail = best[item]
        key: tuple[Any, ...] = (int(inverse), name, positions, *tail_key)
        written = positions if (inverse or positions != (0,)) else ()  # a forward [0] is the default
        path = [(name, written), *tail]
        if global_id is not None:
            if rooted is None or (key, global_id) < rooted[:2]:
                rooted = (key, global_id, path)
        elif source not in best and (source not in onward or key < onward[source][0]):
            onward[source] = (key, path)
    return rooted, onward


def _written(path: list[tuple[str, Positions]]) -> str:
    return ".".join(
        str(Step(name, positions.value() if isinstance(positions, _Position) else positions))
        for name, positions in path
    )


async def _referrers(reader: _Reader, schema: str, frontier: list[Item]) -> list[Referrer]:
    """Who refers to the frontier: the step from each source to an item of it."""
    found: list[Referrer] = []
    steps = [step for in_block, step in frontier if not in_block]
    blocks = {step for in_block, step in frontier if in_block}
    if steps:
        for reference, source in await reader.references_to(steps):
            name, inverse = attribute_name(reference.type), reference.position is None
            positions: Positions = (
                _Position(reader.orders, (False, reference.a, reference.type), reference.b)
                if inverse  # the position among the source's members, by content
                else _position_of(reference.position)
            )
            found.append(((False, reference.a), source.global_id, inverse, name, positions, (False, reference.b)))
        # A node that stands in an inverse of an instance kept in a block: that instance comes before it on the path.
        standing = [node for node in await reader.heads_for(steps) if node.labels & _STANDING]
        await reader.read([node.step for node in standing], 0)
        for node in standing:
            props = reader.pages[node.step][0] if node.step in reader.pages else {}
            for label, attribute in sorted(set(_FROM_BLOCK.values())):
                name = _inverse_name(label, attribute, schema)
                refs = props.get(attribute + STEP_SUFFIX)
                if label not in node.labels or name is None or refs is None:
                    continue
                for block_step in refs if isinstance(refs, list) else [refs]:
                    position = _Position(reader.orders, (True, block_step, name), node.step)
                    found.append(((True, block_step), None, True, name, position, (False, node.step)))
    if blocks:
        for node, kept in await reader.into_blocks(None):
            for key, value in kept.items():
                name = key[: -len(STEP_SUFFIX)]
                listed = list(enumerate(value)) if isinstance(value, list) else [(None, value)]
                for position, block_step in listed:
                    if block_step in blocks:
                        positions = () if position is None else (position,)
                        found.append(((False, node.step), node.global_id, False, name, positions, (True, block_step)))
    return found


def _steps_of(value: Any) -> list[int]:
    return (
        [v for v in value if isinstance(v, int)]
        if isinstance(value, list)
        else [value]
        if isinstance(value, int)
        else []
    )


async def block_references(backend: Backend, model_id: str) -> list[tuple[int, set[int]]]:
    """What each instance kept in a block of the model refers to, by STEP id: references the database does not know."""
    found = []
    for first in sorted(await backend.block_sizes(model_id)):
        for step, statement in statements_of(decode_block(await backend.block_text(model_id, first))):
            found.append((step, {int(number) for number in _REFERENCE.findall(statement.split(b"=", 1)[1])}))
    return found


async def unreachable(graph: Graph | Backend, model_id: str) -> list[dict[str, Any]]:
    """The nodes of the model that no GlobalId reaches, forward or backward, as ``{"step", "ifc_class"}`` by STEP id.

    They are what only a STEP id names, such as unused placements; a check can warn of them, and a change can remove
    them. The search follows the relationships both ways, the inverse attributes a node stands in for an instance kept
    in a block (``_FROM_BLOCK``), and counts a node that a block refers to as reached, since the database does not know
    that reference and the node is not to be removed. Instances kept in blocks are not listed: only their STEP id names
    them, and they cannot be changed through the graph."""
    backend = as_backend(graph)
    nodes = await backend.heads(model_id)
    out: dict[int, set[int]] = {}
    for a, b in await backend.edges(model_id):
        out.setdefault(a, set()).add(b)
    # What a node refers to in a block, by attribute; and the nodes that stand in an inverse of an instance in a block.
    into_blocks: dict[int, set[int]] = {}
    standing: dict[int, set[int]] = {}
    for node, kept in await backend.into_blocks(model_id):
        for value in kept.values():
            into_blocks.setdefault(node.step, set()).update(_steps_of(value))
        for label, attribute in set(_FROM_BLOCK.values()):
            if label in node.labels:
                for block_step in _steps_of(kept.get(attribute + STEP_SUFFIX)):
                    standing.setdefault(block_step, set()).add(node.step)
    from_blocks: set[int] = set()
    for _step, refers in await block_references(backend, model_id):
        from_blocks |= refers
    reached = {node.step for node in nodes if node.global_id is not None or node.step in from_blocks}
    steps = {node.step for node in nodes}
    frontier = list(reached)
    while frontier:
        found: set[int] = set()
        for step in frontier:
            found |= out.get(step, set())
            for block_step in into_blocks.get(step, ()):
                found |= standing.get(block_step, set())
                if block_step in steps:  # a node held by its STEP id, as an owner history is
                    found.add(block_step)
        frontier = list(found - reached)
        reached |= found
    left = [{"step": node.step, "ifc_class": node.ifc_class} for node in nodes if node.step not in reached]
    return sorted(left, key=lambda node: node["step"])
