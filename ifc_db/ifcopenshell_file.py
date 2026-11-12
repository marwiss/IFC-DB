# This file was generated with the assistance of an AI coding tool.
"""A whole model from the graph as an ``ifcopenshell.file``, without STEP text:
``python -m ifc_db.ifcopenshell_file RECORDS TASK [--arguments FILE] [--memory-mb N] [--max-entities N]``.

An ``ifcopenshell.file`` cannot leave the process it is made in, so the model is built in a worker, a task runs on it
there, and the task's answer comes back as JSON. The worker reads the records of
:func:`~ifc_db.exporter.export_records`, which every backend gives, makes every instance with its STEP id through
IfcOpenShell's API, then sets the header and each attribute and reads the value back.

IfcOpenShell's model is not lossless, so the graph stays the archive. What it cannot hold as the graph has it is in the
answer, under ``unheld``, by kind and by place: an enumeration value the schema does not have, such as ``.NULLENUM.``,
and ``$`` in a list are the ones files have. A value IfcOpenShell refuses is left out, and one it holds otherwise, such
as an INTEGER where the schema has a REAL, is left as IfcOpenShell holds it.

A task is a function ``(model, arguments) -> answer``, named ``module:function``, whose answer JSON can carry; an
instance in it becomes ``{"id", "type"}``, a typed value its value. Only the tasks in :data:`TASKS` run, and those a
program has named itself with :func:`register_task`, so that a name in a request or a file cannot run code.
"""

from __future__ import annotations

import argparse
import importlib
import json
import re
import sys
import tempfile
import time
from collections import Counter
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from ifc_db.backends import Backend
from ifc_db.exporter import export_records
from ifc_db.files import DEFAULT_LIMITS, Limits, run_worker
from ifc_db.graph import Graph
from ifc_db.lossless import decode_header, decode_instance
from ifc_db.step import StepError, parse_statement, string_of_atom

TASKS = frozenset({"ifc_db.ifcopenshell_file:classes", "ifc_db.ifcopenshell_file:psets"})
MAX_PLACES = 100  # the places listed in an answer; the counts by kind cover them all
_registered: set[str] = set()
_TASK_NAME = re.compile(r"^[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*:[A-Za-z_]\w*$", re.ASCII)
_KEYWORD = re.compile(rb"#\d+\s*=\s*(\(|[A-Za-z_][A-Za-z0-9_]*)")
_BINARY = re.compile(rb'"(?:0|[0-3][0-9A-Fa-f]+)"')
_HEADER = {b"FILE_DESCRIPTION": "file_description", b"FILE_NAME": "file_name", b"FILE_SCHEMA": "file_schema"}
_LOGICAL = {"T": True, "F": False, "U": "UNKNOWN"}
_LARGEST_ID = 2**31 - 1  # IfcOpenShell keeps an id as a C int


def register_task(name: str) -> None:
    """Let :func:`run_task` run the function ``module:function``, which the worker imports. Name it in the program,
    never from what a request or a file says."""
    if not _TASK_NAME.match(name):
        raise ValueError(f"{name[:80]!r} is not of the form module:function")
    _registered.add(name)


def _allowed(task: str) -> str:
    if task not in TASKS and task not in _registered:
        raise ValueError(f"{task[:80]!r} is no task of ifc_db, and no program has registered it")
    return task


async def run_task(
    graph: Graph | Backend, model_id: str, task: str, arguments: Any = None, *, limits: Limits = DEFAULT_LIMITS
) -> dict[str, Any]:
    """Build the model ``model_id`` as an ``ifcopenshell.file`` in a worker and run ``task`` on it with ``arguments``.
    Returns what :func:`run_task_on_records` does."""
    _allowed(task)
    with tempfile.TemporaryDirectory(prefix="ifc-db-") as tmp:
        records = Path(tmp) / "records.jsonl"
        await export_records(graph, model_id, records)
        return await run_task_on_records(records, task, arguments, limits=limits)


async def run_task_on_records(
    records: Path, task: str, arguments: Any = None, *, limits: Limits = DEFAULT_LIMITS
) -> dict[str, Any]:
    """Run ``task`` on the model the records of an export hold. Returns ``answer``, the task's; ``instances``, how many
    were made; ``unheld``, what IfcOpenShell could not hold, as ``count``, ``kinds`` and the first :data:`MAX_PLACES`
    ``places``; and ``seconds`` per step."""
    command = [sys.executable, "-m", "ifc_db.ifcopenshell_file", str(records), _allowed(task)]
    command += ["--memory-mb", str(limits.memory_mb), "--max-entities", str(limits.max_entities)]
    with tempfile.TemporaryDirectory(prefix="ifc-db-") as tmp:
        given = Path(tmp) / "arguments.json"
        given.write_text(json.dumps(arguments), encoding="utf-8")
        answer = await run_worker(
            [*command, "--arguments", str(given)], "the IfcOpenShell model", limits.timeout_seconds
        )
    return json.loads(answer.strip().splitlines()[-1])


# The tasks of ifc_db. They run in the worker.


def classes(model: Any, _arguments: Any) -> dict[str, int]:
    """The number of instances of each class."""
    return dict(Counter(entity.is_a() for entity in model))


def psets(model: Any, arguments: Any) -> dict[str, Any]:
    """The property and quantity sets of each object and type, or of those whose GlobalIds ``arguments["global_ids"]``
    lists, by GlobalId, as ``ifcopenshell.util.element.get_psets`` gives them. A GlobalId the model lacks has None."""
    import ifcopenshell.util.element

    found = {entity.GlobalId: entity for entity in model.by_type("IfcObjectDefinition")}
    wanted = (arguments or {}).get("global_ids")
    return {
        guid: ifcopenshell.util.element.get_psets(found[guid]) if guid in found else None
        for guid in (wanted if wanted is not None else found)
    }


# The worker


class _Unheld(Exception):
    """A value IfcOpenShell has no form for. The message is its kind."""


def _records(path: Path) -> Iterator[tuple[int, bytes, dict[str, Any]]]:
    """``(step, keyword, record)`` of every instance, after the header line."""
    with path.open(encoding="utf-8") as lines:
        next(lines)
        for line in lines:
            record = json.loads(line)
            if "line" in record:
                found = _KEYWORD.match(record["line"].encode("latin-1"))
                if found is None:
                    raise StepError(f"#{record['step']} in a block is no instance")
                keyword = found.group(1).upper()
            else:
                keyword = str(record["props"]["ifc_class"]).upper().encode("ascii", "replace")
            yield record["step"], keyword, record


class Builder:
    """The instances of a model's records in an ``ifcopenshell.file``, and what it could not hold."""

    def __init__(self, model: Any, schema: Any) -> None:
        import ifcopenshell

        self.model = model
        self.schema = schema
        self.kinds: Counter[str] = Counter()
        self.places: list[dict[str, Any]] = []
        self._instance = ifcopenshell.entity_instance

    def note(self, kind: str, step: int | None, name: str, attribute: str | None = None, detail: str = "") -> None:
        self.kinds[kind] += 1
        if len(self.places) < MAX_PLACES:
            place = {"kind": kind, "step": step, "class": name, "attribute": attribute}
            self.places.append({**place, "detail": detail[:200]} if detail else place)

    def value(self, value: Any, leaf: str) -> Any:
        """A value of IFC-DB's reader (``step.py``) in the form IfcOpenShell takes."""
        if isinstance(value, int):
            try:
                return self.model.by_id(value)
            except RuntimeError:
                raise _Unheld("a reference to an instance the model does not have") from None
        if isinstance(value, list):
            if b"$" in value:
                raise _Unheld("$ in a list")
            return tuple(self.value(item, leaf) for item in value)
        if isinstance(value, tuple):
            keyword, inner = value
            shape = self.schema.defined_type(keyword)
            if shape is None or len(inner) != 1:
                raise _Unheld("a typed value of no type the schema has")
            return self.model.create_entity(keyword.decode("ascii"), self.value(inner[0], shape[1]))
        first = value[:1]
        if first == b"i":
            return int(value[1:])
        if first == b"r":
            return float.fromhex(value[1:].decode("ascii"))
        if first == b"s":
            return string_of_atom(value)
        if first == b".":
            name = value[1:-1].decode("ascii")
            if (leaf == "boolean" and name in ("T", "F")) or (leaf == "logical" and name in _LOGICAL):
                return _LOGICAL[name]
            return name
        if first == b'"':
            if not _BINARY.fullmatch(value):
                raise _Unheld("a binary value that is not one")
            return "".join(f"{int(digit, 16):04b}" for digit in value[2:-1].decode("ascii"))[value[1] - 0x30 :]
        if first == b"x":
            raise _Unheld("a string with bytes above 0x7F")
        raise _Unheld(f"{value[:1].decode('latin-1')!r} inside a value")

    def same(self, given: Any, held: Any) -> bool:
        """Whether IfcOpenShell holds what it was given: an instance by its id, a REAL by its bits, a type as it is."""
        if isinstance(given, self._instance):
            if not isinstance(held, self._instance):
                return False
            if given.id():
                return held.id() == given.id()
            return not held.id() and held.is_a() == given.is_a() and self.same(given.wrappedValue, held.wrappedValue)
        if type(given) is not type(held):
            return False
        if isinstance(given, tuple):
            return len(given) == len(held) and all(map(self.same, given, held))
        if isinstance(given, float):
            return given.hex() == held.hex()
        return given == held

    def put(self, target: Any, index: int, value: Any, leaf: str, step: int | None, name: str, attribute: str) -> None:
        """Set one attribute and read it back."""
        try:
            given = self.value(value, leaf)
            target[index] = given
            held = target[index]
        except _Unheld as exc:
            self.note(str(exc), step, name, attribute)
        except Exception as exc:  # what IfcOpenShell refuses, such as an enumeration value it does not know
            self.note("a value IfcOpenShell refuses", step, name, attribute, f"{type(exc).__name__}: {exc}")
        else:
            if not self.same(given, held):
                self.note("a value IfcOpenShell holds otherwise", step, name, attribute)

    def header(self, header: list[tuple[bytes, list[Any]]]) -> None:
        for keyword, values in header:
            name = keyword.decode("ascii", "replace")
            target = getattr(self.model.header, _HEADER.get(keyword, ""), None)
            if target is None or len(values) != len(target):
                self.note("a header entity IfcOpenShell cannot hold", None, name)
                continue
            for index, (attribute, value) in enumerate(zip(target.get_attribute_names(), values, strict=True)):
                if value == b"$":
                    target[index] = None  # a new file's header has values of its own
                else:
                    self.put(target, index, value, "string", None, name, attribute)

    def shells(self, records: Path, max_entities: int) -> set[int]:
        """Make every instance with its id, unset; returns the ids of those that could not be made."""
        missing: set[int] = set()
        for count, (step, keyword, _record) in enumerate(_records(records), 1):
            if count > max_entities:
                raise ValueError(f"the model has more than {max_entities} instances")
            name = keyword.decode("ascii", "replace")
            if keyword[:1] == b"(":
                self.note("a complex instance", step, name)
            elif step > _LARGEST_ID:
                self.note("an id above 2**31 - 1", step, name)
            else:
                try:
                    self.model.create(name, step)
                    continue
                except RuntimeError:
                    self.note("an instance of a class the schema does not have", step, name)
            missing.add(step)
        return missing

    def attributes(self, records: Path, missing: set[int]) -> int:
        """Set the attributes of every instance that was made; returns how many were."""
        made = 0
        for step, keyword, record in _records(records):
            if step in missing:
                continue
            made += 1
            entity, name = self.model.by_id(step), keyword.decode("ascii")
            try:
                if "line" in record:
                    parameters = parse_statement(record["line"].encode("latin-1").split(b"=", 1)[1].strip()[:-1])[1]
                else:
                    parameters = decode_instance(keyword, record["props"], record["references"], self.schema)
            except ValueError as exc:
                self.note("an instance the graph cannot give back", step, name, None, str(exc))
                continue
            attributes = self.schema.attributes(keyword) or ()
            if len(attributes) != len(parameters):
                self.note("an instance with another number of attributes than its class", step, name)
                continue
            for index, (attribute, value) in enumerate(zip(attributes, parameters, strict=True)):
                if value == b"$":
                    if attribute.derived:
                        self.note("$ where the schema derives the value", step, name, attribute.name)
                elif value == b"*":
                    if not attribute.derived:
                        self.note("* where the schema derives nothing", step, name, attribute.name)
                else:
                    self.put(entity, index, value, attribute.leaf, step, name, attribute.name)
        return made

    def unheld(self) -> dict[str, Any]:
        return {"count": self.kinds.total(), "kinds": dict(self.kinds), "places": self.places}


def build(records: Path, *, max_entities: int = 5_000_000) -> tuple[Any, dict[str, Any]]:
    """The model the records hold as an ``ifcopenshell.file``, and ``instances``, ``unheld`` and ``seconds``."""
    import ifcopenshell

    from ifc_db.schema import Schema

    with records.open(encoding="utf-8") as lines:
        first = json.loads(next(lines))
    model = ifcopenshell.file(schema=first["schema"])
    builder = Builder(model, Schema(first["schema"]))
    builder.header(decode_header(first["ifc_header"]))
    start = time.perf_counter()
    missing = builder.shells(records, max_entities)
    shells = time.perf_counter()
    made = builder.attributes(records, missing)
    seconds = {"shells": round(shells - start, 3), "attributes": round(time.perf_counter() - shells, 3)}
    return model, {"instances": made, "unheld": builder.unheld(), "seconds": seconds}


def _task(name: str) -> Any:
    if not _TASK_NAME.match(name):
        raise ValueError(f"{name[:80]!r} is not of the form module:function")
    module, function = name.split(":")
    return getattr(importlib.import_module(module), function)


def _plain(value: Any) -> Any:
    """What JSON has no form for in a task's answer: an instance, and a typed value."""
    import ifcopenshell

    if isinstance(value, ifcopenshell.entity_instance):
        return {"id": value.id(), "type": value.is_a()} if value.id() else value.wrappedValue
    raise TypeError(f"a {type(value).__name__} in the answer")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ifc-db-ifcopenshell-file")
    parser.add_argument("records", type=Path)
    parser.add_argument("task", help="module:function, called with the model and the arguments")
    parser.add_argument("--arguments", type=Path, help="a JSON file")
    parser.add_argument("--memory-mb", type=int, default=0)
    parser.add_argument("--max-entities", type=int, default=5_000_000)
    args = parser.parse_args(argv)

    from ifc_db.worker import keep_stdout_for_the_answer, limit_memory

    if args.memory_mb:
        limit_memory(args.memory_mb)
    keep_stdout_for_the_answer()
    try:
        task = _task(args.task)
        arguments = json.loads(args.arguments.read_text(encoding="utf-8")) if args.arguments else None
        model, built = build(args.records, max_entities=args.max_entities)
    except (StepError, ValueError, KeyError, StopIteration, OSError, ImportError, AttributeError) as exc:
        sys.stderr.write(json.dumps({"error": f"{type(exc).__name__}: {str(exc)[:500]}"}) + "\n")
        return 3
    start = time.perf_counter()
    try:
        answer = task(model, arguments)
        built["seconds"]["task"] = round(time.perf_counter() - start, 3)
        text = json.dumps({"answer": answer, **built}, default=_plain)
    except Exception as exc:
        sys.stderr.write(json.dumps({"error": f"the task: {type(exc).__name__}: {str(exc)[:500]}"}) + "\n")
        return 4
    sys.stdout.write(text + "\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
