# This file was generated with the assistance of an AI coding tool.
"""PostgreSQL: a model in four tables, over psycopg 3 (the extra ``postgresql``).

The tables are the neutral form every backend holds, and what the backend's steps need:

- ``model``: a model's record, every property of it as JSON in ``facts``, and the STEP id of its ``IfcProject``.
- ``entity``: an instance as a row by ``(model_id, step)``, with the class and its supertypes as ``labels`` and its
  properties as JSON in ``props``: values, rows of points as lists of numbers, nested lists and tagged JSON as their
  text, and the side keys ``…__type`` and ``…__step``, as Neo4j holds them.
- ``reference``: a reference from ``a`` to ``b`` of a ``type``, with its ``position``, ``[i]`` in a list and
  ``[row, column]`` in a list of lists, and none for an inverse one. A foreign key holds both ends to rows of the model.
- ``block``: a run of instances kept as STEP text, by the model and its first STEP id.

``props`` and ``facts`` are ``json``, which keeps the text it is given, not ``jsonb``, which keeps numbers as
``numeric``: -0.0 would come back as 0, and a string with ``\\u0000`` would be refused. So every value comes back as
it went in. The tables are the ground for the typed tables of the schema's plan (:mod:`ifc_db.plan`): a table per class
with a row by ``(model_id, step)`` beside the one in ``entity``, with what fits typed columns there and only the rest
left in ``props``.

Every value is a parameter, and every table and column name goes through :class:`psycopg.sql.Identifier`. The tables
are in a schema of their own, ``ifc_db`` unless another is given. psycopg's async connection refuses the event loop
Windows has by default, which the workers' processes need there, so the driver's ordinary connection runs in a thread,
one transaction at a time, and every call of the backend is one transaction.
"""

from __future__ import annotations

import asyncio
import json
import string
from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import TYPE_CHECKING, Any, ClassVar, LiteralString, TypeVar

from ifc_db.backends.base import Backend
from ifc_db.records import Block, NewEntity, Reference
from ifc_db.schema import safe_identifier

if TYPE_CHECKING:
    import psycopg
    from psycopg import sql

T = TypeVar("T")
SCHEMA = "ifc_db"
TABLES = ("model", "entity", "reference", "block")

_SCHEMA: tuple[LiteralString, ...] = (
    "CREATE SCHEMA IF NOT EXISTS {schema}",
    "CREATE TABLE IF NOT EXISTS {model} ({id} text PRIMARY KEY, {facts} json NOT NULL, {project} bigint)",
    "CREATE TABLE IF NOT EXISTS {entity} ({model_id} text NOT NULL, {step} bigint NOT NULL, "
    "{labels} text[] NOT NULL, {props} json NOT NULL, PRIMARY KEY ({model_id}, {step}))",
    "CREATE TABLE IF NOT EXISTS {reference} ({model_id} text NOT NULL, {a} bigint NOT NULL, {type} text NOT NULL, "
    "{position} integer[], {b} bigint NOT NULL, "
    "FOREIGN KEY ({model_id}, {a}) REFERENCES {entity} ON DELETE CASCADE, "
    "FOREIGN KEY ({model_id}, {b}) REFERENCES {entity} ON DELETE CASCADE)",
    "CREATE INDEX IF NOT EXISTS {reference_a} ON {reference} ({model_id}, {a})",
    "CREATE INDEX IF NOT EXISTS {reference_b} ON {reference} ({model_id}, {b})",
    "CREATE TABLE IF NOT EXISTS {block} ({model_id} text NOT NULL REFERENCES {model} ON DELETE CASCADE, "
    "{first_step} bigint NOT NULL, {instances} integer NOT NULL, {text} text NOT NULL, "
    "PRIMARY KEY ({model_id}, {first_step}))",
)
_SQL: dict[str, LiteralString] = {
    "model": "SELECT {facts} FROM {model} WHERE {id} = %s",
    "models": "SELECT {id}, {facts} FROM {model}",
    "new_model": "INSERT INTO {model} ({id}, {facts}) VALUES (%s, %s::json) ON CONFLICT ({id}) DO NOTHING",
    "lock_model": "SELECT {facts} FROM {model} WHERE {id} = %s FOR UPDATE",
    "set_facts": "UPDATE {model} SET {facts} = %s::json WHERE {id} = %s",
    "delete_model": "DELETE FROM {model} WHERE {id} = %s",
    "link_project": "UPDATE {model} SET {project} = (SELECT min({step}) FROM {entity} "
    "WHERE {model_id} = %s AND {labels} @> %s::text[]) WHERE {id} = %s",
    "copy_entities": "COPY {entity} ({model_id}, {step}, {labels}, {props}) FROM STDIN",
    "copy_references": "COPY {reference} ({model_id}, {a}, {type}, {position}, {b}) FROM STDIN",
    "copy_blocks": "COPY {block} ({model_id}, {first_step}, {instances}, {text}) FROM STDIN",
    "steps": "SELECT {step} FROM {entity} WHERE {model_id} = %s",
    "entities": "SELECT {step}, {props} FROM {entity} WHERE {model_id} = %s AND {step} = ANY(%s::bigint[])",
    "references": "SELECT {a}, {type}, {position}, {b} FROM {reference} "
    "WHERE {model_id} = %s AND {a} = ANY(%s::bigint[]) AND {position} IS NOT NULL",
    "block_sizes": "SELECT {first_step}, {instances} FROM {block} WHERE {model_id} = %s",
    "block_text": "SELECT {text} FROM {block} WHERE {model_id} = %s AND {first_step} = %s",
    "delete_blocks": "DELETE FROM {block} WHERE {model_id} = %s",
    "delete_references": "DELETE FROM {reference} WHERE {model_id} = %s",
    "delete_entities": "DELETE FROM {entity} WHERE {model_id} = %s",
    "count_entities": "SELECT count(*) FROM {entity} WHERE {model_id} = %s",
    "count_references": "SELECT count(*) FROM {reference} WHERE {model_id} = %s",
    "count_blocks": "SELECT count(*), coalesce(sum({instances}), 0) FROM {block} WHERE {model_id} = %s",
}
# The types COPY writes as; JSON is text that is already JSON, which psycopg's own dumper for json would encode again.
_TYPES = {
    "copy_entities": ("text", "int8", "text[]", "text"),
    "copy_references": ("text", "int8", "text", "int4[]", "int8"),
    "copy_blocks": ("text", "int8", "int4", "text"),
}


def _json(value: Any) -> str:
    """A value as JSON text that ``json.loads`` reads back as the same value: ASCII, so that half of a surrogate pair
    goes as its escape, and no NaN or infinity, which JSON has no form for."""
    return json.dumps(value, allow_nan=False)


def _position(value: Any) -> list[int] | None:
    """A reference's position as the array that is stored: ``[i]`` for ``i``, ``[row, column]`` as it is, and None
    for an inverse reference. Any other value is refused, since it would not come back as it was."""
    if value is None:
        return None
    if type(value) is int:
        return [value]
    if isinstance(value, list) and len(value) == 2 and all(type(item) is int for item in value):
        return value
    raise ValueError(f"a reference's position is an integer or [row, column], not {value!r}")


def statement(template: LiteralString, schema: str) -> sql.Composed:
    """A statement of the backend: every ``{name}`` in ``template`` is an identifier, a table of :data:`TABLES` in
    ``schema`` and ``{schema}`` the schema itself, and every value is a ``%s`` parameter."""
    from psycopg import sql

    names = {field for _text, field, _spec, _conversion in string.Formatter().parse(template) if field}
    identifiers = {
        name: sql.Identifier(schema, name) if name in TABLES else sql.Identifier(schema if name == "schema" else name)
        for name in names
    }
    return sql.SQL(template).format(**identifiers)


class PostgresBackend(Backend):
    """A PostgreSQL database, by a libpq ``conninfo`` (``"host=… dbname=…"`` or ``"postgresql://…"``) and the
    connection's other ``params``, such as ``password``. The tables are in ``schema``. The connection opens when it is
    first used, and anew when it has broken."""

    name: ClassVar[str] = "postgresql"

    def __init__(self, conninfo: str = "", *, schema: str = SCHEMA, **params: Any) -> None:
        try:
            import psycopg
        except ImportError as exc:  # pragma: no cover - depends on the optional extra
            raise ImportError("PostgreSQL needs psycopg; install ifc-db with the extra 'postgresql'") from exc
        self._psycopg = psycopg
        self._conninfo, self._params = conninfo, params
        self.schema = schema
        self._ddl = [statement(template, schema) for template in _SCHEMA]
        self._sql = {key: statement(template, schema) for key, template in _SQL.items()}
        self._connection: psycopg.Connection[Any] | None = None
        self._lock = asyncio.Lock()

    async def close(self) -> None:
        async with self._lock:
            if self._connection is not None:
                await asyncio.to_thread(self._connection.close)
                self._connection = None

    async def __aenter__(self) -> PostgresBackend:
        return self

    async def __aexit__(self, *_exc: object) -> None:
        await self.close()

    async def _call(self, work: Callable[[psycopg.Cursor[Any]], T]) -> T:
        """``work`` with a cursor, in a transaction of its own, in a thread."""
        async with self._lock:
            return await asyncio.to_thread(lambda: self._transaction(work))

    def _transaction(self, work: Callable[[psycopg.Cursor[Any]], T]) -> T:
        connection = self._connection
        if connection is None or connection.broken or connection.closed:
            connection = self._psycopg.connect(self._conninfo, autocommit=True, **self._params)
            self._connection = connection
        with connection.transaction(), connection.cursor() as cursor:
            return work(cursor)

    async def run(
        self, query: LiteralString | sql.SQL | sql.Composed, params: Sequence[Any] | Mapping[str, Any] = ()
    ) -> list[dict[str, Any]]:
        """A statement with its values as parameters, in a transaction of its own. Returns its rows as dicts."""
        from psycopg.rows import dict_row

        def work(cursor: psycopg.Cursor[Any]) -> list[dict[str, Any]]:
            with cursor.connection.cursor(row_factory=dict_row) as rows:
                rows.execute(query, params)
                return rows.fetchall() if rows.description else []

        return await self._call(work)

    def _copy(self, cursor: psycopg.Cursor[Any], key: str, rows: Iterable[Sequence[Any]]) -> None:
        """The rows into a table with COPY, which must take every one of them."""
        written = 0
        with cursor.copy(self._sql[key]) as copy:
            copy.set_types(list(_TYPES[key]))
            for row in rows:
                copy.write_row(row)
                written += 1
        if cursor.rowcount != written:
            raise RuntimeError(f"PostgreSQL took {cursor.rowcount} of {written} rows")

    async def ensure_schema(self) -> None:
        """Make the schema, the tables and the indexes that are not there yet."""

        def work(cursor: psycopg.Cursor[Any]) -> None:
            for each in self._ddl:
                cursor.execute(each)

        await self._call(work)

    async def counts(self, model_id: str) -> dict[str, int]:
        """What the database holds of a model: its nodes, the references between them, its blocks and the instances
        in those."""

        def work(cursor: psycopg.Cursor[Any]) -> dict[str, int]:
            found = []
            for key in ("count_entities", "count_references", "count_blocks"):
                cursor.execute(self._sql[key], (model_id,))
                found += cursor.fetchone() or ()
            return dict(zip(("entities", "relationships", "blocks", "in_blocks"), map(int, found), strict=True))

        return await self._call(work)

    # The model's record

    async def model(self, model_id: str) -> dict[str, Any] | None:
        def work(cursor: psycopg.Cursor[Any]) -> dict[str, Any] | None:
            cursor.execute(self._sql["model"], (model_id,))
            row = cursor.fetchone()
            return None if row is None else {**row[0], "id": model_id}

        return await self._call(work)

    async def models(self) -> list[dict[str, Any]]:
        """In the order of the ids by their characters, as Neo4j sorts them, whatever the database's collation."""

        def work(cursor: psycopg.Cursor[Any]) -> list[dict[str, Any]]:
            cursor.execute(self._sql["models"])
            return [
                {"id": model_id, "imported_at": facts.get("imported_at"), "state": facts.get("state")}
                for model_id, facts in sorted(cursor.fetchall(), key=lambda row: row[0])
            ]

        return await self._call(work)

    async def start_import(self, model_id: str, form_version: int) -> None:
        def work(cursor: psycopg.Cursor[Any]) -> None:
            cursor.execute(self._sql["new_model"], (model_id, "{}"))
            self._merge(cursor, model_id, {"format": "step", "form_version": form_version}, ("imported_at",))

        await self._call(work)

    async def set_facts(self, model_id: str, facts: Mapping[str, Any]) -> None:
        await self._call(lambda cursor: self._merge(cursor, model_id, facts, ()))

    def _merge(
        self, cursor: psycopg.Cursor[Any], model_id: str, facts: Mapping[str, Any], remove: Iterable[str]
    ) -> None:
        """Set ``facts`` on the record, if there is one, and take ``remove`` away and every fact that is None."""
        cursor.execute(self._sql["lock_model"], (model_id,))
        row = cursor.fetchone()
        if row is None:
            return
        merged = {**row[0], **facts}
        for key in (*remove, *(key for key, value in facts.items() if value is None)):
            merged.pop(key, None)
        cursor.execute(self._sql["set_facts"], (_json(merged), model_id))

    # A load

    async def add_entities(self, model_id: str, entities: Sequence[NewEntity]) -> None:
        """The properties and the rows of points of each, as JSON; the keys are columns of their own."""
        rows = [
            (
                model_id,
                entity.step,
                [safe_identifier(label) for label in entity.labels],
                _json({**entity.props, **entity.points}),
            )
            for entity in entities
        ]
        if rows:
            await self._call(lambda cursor: self._copy(cursor, "copy_entities", rows))

    async def add_blocks(self, model_id: str, blocks: Sequence[Block]) -> None:
        rows = [(model_id, block.first, block.instances, block.text) for block in blocks]
        if rows:
            await self._call(lambda cursor: self._copy(cursor, "copy_blocks", rows))

    async def add_references(self, model_id: str, references: Sequence[Reference]) -> None:
        rows = [
            (model_id, reference.a, safe_identifier(reference.type), _position(reference.position), reference.b)
            for reference in references
        ]
        if rows:
            await self._call(lambda cursor: self._copy(cursor, "copy_references", rows))

    async def link_project(self, model_id: str) -> None:
        await self._call(lambda cursor: cursor.execute(self._sql["link_project"], (model_id, ["IfcProject"], model_id)))

    # What an export reads back

    async def steps(self, model_id: str) -> list[int]:
        def work(cursor: psycopg.Cursor[Any]) -> list[int]:
            cursor.execute(self._sql["steps"], (model_id,))
            return [step for (step,) in cursor.fetchall()]

        return await self._call(work)

    async def entity_page(self, model_id: str, steps: Sequence[int]) -> list[tuple[int, dict[str, Any], list[Any]]]:
        """The rows and their references in two statements, put together here, with the keys as Neo4j has them."""

        def work(cursor: psycopg.Cursor[Any]) -> list[tuple[int, dict[str, Any], list[Any]]]:
            wanted = list(steps)
            cursor.execute(self._sql["references"], (model_id, wanted))
            references: dict[int, list[Any]] = {}
            for a, kind, position, b in cursor.fetchall():
                references.setdefault(a, []).append([kind, position[0] if len(position) == 1 else position, b])
            cursor.execute(self._sql["entities"], (model_id, wanted))
            return [
                (
                    step,
                    {**props, "id": f"{model_id}:{step}", "step_id": step, "model_id": model_id},
                    references.get(step, []),
                )
                for step, props in cursor.fetchall()
            ]

        return await self._call(work)

    async def block_sizes(self, model_id: str) -> dict[int, int]:
        def work(cursor: psycopg.Cursor[Any]) -> dict[int, int]:
            cursor.execute(self._sql["block_sizes"], (model_id,))
            return dict(cursor.fetchall())

        return await self._call(work)

    async def block_text(self, model_id: str, first: int) -> str:
        def work(cursor: psycopg.Cursor[Any]) -> str:
            cursor.execute(self._sql["block_text"], (model_id, first))
            row = cursor.fetchone()
            if row is None:
                raise LookupError(f"the model has no block that begins at {first}")
            return row[0]

        return await self._call(work)

    # Taking a model out

    async def delete_blocks(self, model_id: str) -> None:
        await self._call(lambda cursor: cursor.execute(self._sql["delete_blocks"], (model_id,)))

    async def delete_entities(self, model_id: str) -> int:
        def work(cursor: psycopg.Cursor[Any]) -> int:
            cursor.execute(self._sql["delete_references"], (model_id,))
            cursor.execute(self._sql["delete_entities"], (model_id,))
            return cursor.rowcount

        return await self._call(work)

    async def delete_record(self, model_id: str, *, keep: bool) -> None:
        def work(cursor: psycopg.Cursor[Any]) -> None:
            if keep:
                self._merge(cursor, model_id, {}, ("imported_at",))
                return
            cursor.execute(self._sql["lock_model"], (model_id,))
            row = cursor.fetchone()
            if row is not None and (row[0].get("format") or "step") == "step":
                cursor.execute(self._sql["delete_model"], (model_id,))

        await self._call(work)

    # Not built for PostgreSQL yet: the paths and inverses, and the spatial layer. Each says so when it is asked.

    async def _not_yet(self, what: str) -> Any:
        raise NotImplementedError(f"{what} is not built for PostgreSQL yet")

    async def heads(self, model_id: str, steps: Sequence[int] | None = None) -> Any:
        return await self._not_yet("following paths")

    async def heads_by_global_id(self, model_id: str, global_id: str) -> Any:
        return await self._not_yet("following paths")

    async def references_from(self, model_id: str, steps: Sequence[int], types: Any = None) -> Any:
        return await self._not_yet("following paths")

    async def references_to(self, model_id: str, steps: Sequence[int]) -> Any:
        return await self._not_yet("following paths")

    async def edges(self, model_id: str) -> Any:
        return await self._not_yet("following paths")

    async def into_blocks(self, model_id: str, label: str | None = None) -> Any:
        return await self._not_yet("following paths")

    async def delete_nodes(self, model_id: str, steps: Sequence[int]) -> None:
        await self._not_yet("taking nodes out one by one")

    async def delete_inverses_to(self, model_id: str, steps: Sequence[int]) -> int:
        return await self._not_yet("making the inverse relationships anew")

    async def count_products(self, model_id: str, products: Sequence[Mapping[str, Any]]) -> int:
        return await self._not_yet("the spatial layer")

    async def clear_spatial(self, model_id: str) -> None:
        await self._not_yet("the spatial layer")

    async def set_boxes(self, model_id: str, boxes: Sequence[Mapping[str, Any]]) -> None:
        await self._not_yet("the spatial layer")

    async def set_meshes(self, model_id: str, meshes: Sequence[Mapping[str, Any]]) -> None:
        await self._not_yet("the spatial layer")

    async def refresh_indexes(self) -> None:
        return None

    async def overlapping_boxes(
        self, model_id: str, other_model_id: str, *, clearance: float, exclude: Sequence[str]
    ) -> list[dict[str, Any]]:
        return await self._not_yet("the spatial layer")
