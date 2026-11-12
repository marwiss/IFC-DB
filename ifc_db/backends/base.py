# This file was generated with the assistance of an AI coding tool.
"""What the core asks of a database that holds models.

A backend gives simple steps, each in its database's own language: the model's record, the nodes, blocks and
references of a load, and what an export reads back. The algorithms stay in the core, so that every backend gives the
same answers. What is read back has today's form on Neo4j, whatever the backend stores: values as the records have
them, rows of points as rows of coordinates, and a reference as ``[type, position, STEP id]``.
"""

from __future__ import annotations

import abc
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, ClassVar

from ifc_db.lossless import STEP_SUFFIX
from ifc_db.queries import NamedQuery, UnknownQuery
from ifc_db.records import Block, NewEntity, Reference


class Backend(abc.ABC):
    """One database. ``name`` is what a server can announce, such as ``neo4j``."""

    name: ClassVar[str]

    # The model's record

    @abc.abstractmethod
    async def model(self, model_id: str) -> dict[str, Any] | None:
        """Every property of the model's record, or None when there is no such model."""

    @abc.abstractmethod
    async def models(self) -> list[dict[str, Any]]:
        """``{"id", "imported_at", "state"}`` of every model, in the order of the ids."""

    @abc.abstractmethod
    async def start_import(self, model_id: str, form_version: int) -> None:
        """Make the record if there is none, as a STEP model of this form, and take away ``imported_at``."""

    @abc.abstractmethod
    async def set_facts(self, model_id: str, facts: Mapping[str, Any]) -> None:
        """Add these values to the record, over those it has; a value of None takes its key away."""

    # A load

    @abc.abstractmethod
    async def add_entities(self, model_id: str, entities: Sequence[NewEntity]) -> None:
        """Add these instances as nodes; none of them is there yet."""

    @abc.abstractmethod
    async def add_blocks(self, model_id: str, blocks: Sequence[Block]) -> None:
        """Add these blocks to the model."""

    @abc.abstractmethod
    async def add_references(self, model_id: str, references: Sequence[Reference]) -> None:
        """Add these references between nodes that are there."""

    @abc.abstractmethod
    async def link_project(self, model_id: str) -> None:
        """Tie the record to the model's ``IfcProject``, if it has one."""

    # What an export reads back

    @abc.abstractmethod
    async def steps(self, model_id: str) -> list[int]:
        """The STEP ids of the model's nodes, in no given order."""

    @abc.abstractmethod
    async def entity_page(self, model_id: str, steps: Sequence[int]) -> list[tuple[int, dict[str, Any], list[Any]]]:
        """``(step, properties, references)`` for these nodes, in no given order, with the references that have a
        position, each as ``[type, position, STEP id]``."""

    @abc.abstractmethod
    async def block_sizes(self, model_id: str) -> dict[int, int]:
        """The number of instances in each of the model's blocks, by the block's first STEP id."""

    @abc.abstractmethod
    async def block_text(self, model_id: str, first: int) -> str:
        """The text of the block that begins at ``first``."""

    # Taking a model out

    @abc.abstractmethod
    async def delete_blocks(self, model_id: str) -> None:
        """Remove the model's blocks."""

    @abc.abstractmethod
    async def delete_entities(self, model_id: str) -> int:
        """Remove the model's nodes and their relationships. Returns how many nodes."""

    @abc.abstractmethod
    async def delete_record(self, model_id: str, *, keep: bool) -> None:
        """Remove the record of a STEP model, or, with ``keep``, only its ``imported_at``."""

    # Spatial layer

    @abc.abstractmethod
    async def count_products(self, model_id: str, products: Sequence[Mapping[str, Any]]) -> int:
        """How many of these products, each with its ``step`` and ``global_id``, are nodes of the model with that
        GlobalId."""

    @abc.abstractmethod
    async def clear_spatial(self, model_id: str) -> None:
        """Take the boxes and the meshes away from the model's nodes."""

    @abc.abstractmethod
    async def set_boxes(self, model_id: str, boxes: Sequence[Mapping[str, Any]]) -> None:
        """Set ``bbox_min``, ``bbox_max`` and ``bbox_centre``, each ``[x, y, z]`` in a box, on the node ``step``."""

    @abc.abstractmethod
    async def set_meshes(self, model_id: str, meshes: Sequence[Mapping[str, Any]]) -> None:
        """Set ``mesh_points`` from a mesh's ``points``, each ``[x, y, z]``, and ``mesh_faces`` from its ``faces`` on
        the node ``step``. The core sends a few meshes at a time, for they are long."""

    @abc.abstractmethod
    async def refresh_indexes(self) -> None:
        """Make the index of the boxes anew after they are set, where the database does not keep it up to date."""

    @abc.abstractmethod
    async def overlapping_boxes(
        self, model_id: str, other_model_id: str, *, clearance: float, exclude: Sequence[str]
    ) -> list[dict[str, Any]]:
        """The pairs of products, one of ``model_id`` and one of ``other_model_id``, whose boxes overlap or come
        within ``clearance`` of each other, leaving out the classes in ``exclude``; within one model, each pair once,
        with the lower STEP id first. Each pair is ``{"step", "global_id", "ifc_class", "other_step",
        "other_global_id", "other_ifc_class"}``, in the order of ``step`` and then ``other_step``."""

    # Taking a model out a little at a time

    async def delete_some(self, model_id: str, limit: int) -> int:
        """Remove at most ``limit`` of the model's blocks, or, when it has none left, of its nodes with their
        relationships, so that a database at its memory limit can take each step. Returns how many, and 0 when no more
        than the record is left. A backend that cannot take a few at a time removes them all at once."""
        await self.delete_blocks(model_id)
        return await self.delete_entities(model_id)

    # Named queries

    def has_query(self, query: NamedQuery) -> bool:
        """Whether the backend has a text for the query in its database's language. A backend has none of its own."""
        return False

    async def read(
        self, query: NamedQuery, params: Mapping[str, Any], *, timeout_seconds: float
    ) -> list[dict[str, Any]]:
        """The rows of a named query as dicts by its columns, within ``timeout_seconds``. ``params`` are the query's
        own, checked, with ``model_id``, and with ``row_limit``, the most rows to give, for one of the catalogue.
        Raises :class:`~ifc_db.queries.UnknownQuery` when the backend has no text for the query, before anything is
        asked, and ``TimeoutError`` when the time is up."""
        raise UnknownQuery(f"{self.name} has no query named {query.name[:60]!r}")

    # Paths and inverses: what the searches of ifc_db.paths and ifc_db.editing read and change. A node is named by its
    # STEP id, only the model's own nodes count, and every answer is in no given order.

    @abc.abstractmethod
    async def heads(self, model_id: str, steps: Sequence[int] | None = None) -> list[Head]:
        """The heads of these nodes, of those that are there; of every node of the model when ``steps`` is None."""

    @abc.abstractmethod
    async def heads_by_global_id(self, model_id: str, global_id: str) -> list[Head]:
        """The heads of the nodes of the model with this GlobalId."""

    @abc.abstractmethod
    async def references_from(
        self, model_id: str, steps: Sequence[int], types: Collection[str] | None = None
    ) -> list[tuple[Reference, Head]]:
        """The relationships from these nodes, of these types if given, inverse ones too, each with the head of the
        node it goes to."""

    @abc.abstractmethod
    async def references_to(self, model_id: str, steps: Sequence[int]) -> list[tuple[Reference, Head]]:
        """The relationships to these nodes, inverse ones too, each with the head of the node it comes from."""

    @abc.abstractmethod
    async def edges(self, model_id: str) -> list[tuple[int, int]]:
        """Every relationship between the model's nodes, as ``(from, to)``."""

    @abc.abstractmethod
    async def into_blocks(self, model_id: str, label: str | None = None) -> list[tuple[Head, dict[str, Any]]]:
        """The nodes, with ``label`` if given, that keep the STEP id of an instance that is no node, each with those
        properties: ``<attribute>__step``, a STEP id or a list of them."""

    @abc.abstractmethod
    async def delete_nodes(self, model_id: str, steps: Sequence[int]) -> None:
        """Remove these nodes and their relationships."""

    @abc.abstractmethod
    async def delete_inverses_to(self, model_id: str, steps: Sequence[int]) -> int:
        """Remove the inverse relationships to these nodes, those without a position. Returns how many."""


# Paths and inverses


@dataclass(frozen=True)
class Head:
    """What a search needs to know of a node: its STEP id, its class, its labels, and its GlobalId if it has one."""

    step: int
    ifc_class: str | None
    labels: frozenset[str]
    global_id: str | None


def head(row: Mapping[str, Any]) -> Head:
    """The head in a row with the columns ``step``, ``ifc_class``, ``labels`` and ``global_id``."""
    return Head(row["step"], row["ifc_class"], frozenset(row["labels"]), row["global_id"])


def kept_steps(properties: Mapping[str, Any]) -> dict[str, Any]:
    """The properties that keep the STEP id of an instance that is no node."""
    return {key: value for key, value in properties.items() if key.endswith(STEP_SUFFIX)}
