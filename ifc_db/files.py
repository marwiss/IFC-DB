# This file was generated with the assistance of an AI coding tool.
"""A whole IFC file into the graph, and back out as a file.

:func:`import_file` converts a file in a process of its own, with a time limit and a memory limit (POSIX), loads the
records into the graph and marks the model ``done``. :func:`export_file` writes a model back from what the graph holds,
in a process of its own too. Programs with their own idea of a model, such as Dataregium, which ties a model to a
project and a document version, use the parts directly: :func:`convert_file`, :func:`~ifc_db.importer.import_records`,
:func:`~ifc_db.exporter.export_records` and :func:`write_file`. :func:`check_ids` checks a file against IDS files, in a
process of its own as well.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import signal
import sys
import tempfile
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TypeVar

from ifc_db.backends import as_backend
from ifc_db.exporter import export_records
from ifc_db.graph import FORM_VERSION, Graph
from ifc_db.importer import _now, import_records

T = TypeVar("T")
CLEANUP_BATCH = 100  # blocks or nodes at a time, when what is taken out after a failure may be what filled the memory
CLEANUP_ATTEMPTS = 6  # a step of it that is refused is tried again, after 0.5, 1, 2, 4 and 8 s


@dataclass(frozen=True)
class Limits:
    """What a conversion or a writing may take. A crash or a hang ends its process, not the caller. A file larger than
    ``max_file_mb`` is refused before a worker starts on it; 0 lets a file of any size through."""

    timeout_seconds: float = 900.0
    memory_mb: int = 4096
    max_entities: int = 5_000_000
    max_file_mb: int = 0


DEFAULT_LIMITS = Limits()
_RLIMIT = sys.platform != "win32"  # the memory limit is POSIX's RLIMIT_AS, which a worker on Windows goes without


class ConversionFailed(RuntimeError):
    """The file could not be converted, written or checked. The message says why, and never quotes the file at
    length."""


def _check_size(source: Path, limits: Limits) -> None:
    """Refuse ``source`` if it is larger than ``limits.max_file_mb``, before the heavy work starts."""
    with contextlib.suppress(OSError):  # a file that cannot be read is the worker's to report
        size = source.stat().st_size / 2**20
        if limits.max_file_mb and size > limits.max_file_mb:
            raise ConversionFailed(f"the file is {size:.1f} MB, larger than the limit of {limits.max_file_mb} MB")


def worker_environment(threads: int = 1) -> dict[str, str]:
    """The environment a worker runs in: this one, with OpenBLAS kept to one thread and glibc's malloc to two arenas
    unless they are set already. Every thread and arena reserves address space, which the memory limit (``RLIMIT_AS``)
    counts, and OpenBLAS would start a thread per core that a worker does not use."""
    environment = dict(os.environ)
    environment.setdefault("OPENBLAS_NUM_THREADS", "1")
    environment.setdefault("MALLOC_ARENA_MAX", "2")
    return environment


def _option(command: list[str], name: str) -> int:
    """The number after the option ``name`` in ``command``, or 0."""
    try:
        return int(command[command.index(name) + 1])
    except (ValueError, IndexError):
        return 0


def _signal_name(number: int) -> str:
    with contextlib.suppress(ValueError):
        return signal.Signals(number).name
    return f"signal {number}"


def _out_of_memory(returncode: int, texts: list[str], limited: bool) -> str | None:
    """What shows that a worker ran out of memory, or None. Any worker can show it as a MemoryError. Under its memory
    limit (``RLIMIT_AS``) it can also end by a signal, OpenBLAS can give up, or its libraries can fail to load."""
    if any(text.startswith("MemoryError") or "bad_alloc" in text for text in texts):
        return "MemoryError"
    if not limited:
        return None
    if blas := next((text for text in texts if text.startswith("OpenBLAS")), None):
        return blas[:120]
    if returncode < 0:
        return f"ended by {_signal_name(-returncode)}"
    if any(text.startswith("ImportError") or "failed to map segment" in text for text in texts):
        return "ImportError while it loads its libraries"
    return None


async def run_worker(command: list[str], what: str, seconds: float, *, answers: tuple[int, ...] = (0,)) -> str:
    """Run a worker with a time limit, in :func:`worker_environment`. Returns what it wrote to stdout. An exit code in
    ``answers`` with something on stdout is an answer, whatever stderr says; any other code is a failure, as is running
    out of memory. The memory limit is the command's ``--memory-mb``, which the worker applies, and the geometry's
    threads are its ``--threads``."""
    environment = worker_environment(max(1, _option(command, "--threads")))
    process = await asyncio.create_subprocess_exec(
        *command, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, env=environment
    )
    try:
        stdout, stderr = await asyncio.wait_for(process.communicate(), timeout=seconds)
    except TimeoutError:
        process.kill()
        await process.wait()
        raise ConversionFailed(f"{what} took longer than {seconds:.0f} s") from None
    returncode = process.returncode or 0
    lines = stderr.decode("utf-8", "replace").strip().splitlines()
    detail = lines[-1] if lines else f"exit code {returncode}"
    with contextlib.suppress(ValueError, AttributeError):
        detail = str(json.loads(detail).get("error", detail))
    memory_mb = _option(command, "--memory-mb") if _RLIMIT else 0
    answered = returncode in answers and stdout.strip()  # a warning on stderr, as OpenBLAS gives, does not undo it
    if returncode and not answered and (cause := _out_of_memory(returncode, [*lines, detail], memory_mb > 0)):
        limit = f" under its limit of {memory_mb} MB" if memory_mb > 0 else ""
        raise ConversionFailed(f"{what} ran out of memory{limit} ({cause})")
    if returncode not in answers:
        reason = f"ended by {_signal_name(-returncode)}" if returncode < 0 else detail
        raise ConversionFailed(f"{what} failed: {reason}")
    return stdout.decode("utf-8")


async def convert_file(
    source: Path,
    records: Path,
    *,
    lossless: bool = True,
    include_geometry: bool = False,
    geometry_in_blocks: bool = False,
    limits: Limits = DEFAULT_LIMITS,
) -> dict[str, Any]:
    """Convert ``source`` into records at ``records``. Returns the header: schema, the file's header and the counts.

    The geometry is a skeleton by default: what shapes are made of stays STEP text in blocks, and the rest are nodes.
    ``include_geometry`` makes every instance a node, and ``geometry_in_blocks`` keeps all geometry in blocks."""
    _check_size(source, limits)
    command = [
        sys.executable,
        "-m",
        "ifc_db.worker",
        str(source),
        str(records),
        "--memory-mb",
        str(limits.memory_mb),
        "--max-entities",
        str(limits.max_entities),
    ]
    if include_geometry:
        command.append("--include-geometry")
    if geometry_in_blocks:
        command.append("--geometry-in-blocks")
    if lossless:
        command.append("--lossless")
    answer = await run_worker(command, "the conversion", limits.timeout_seconds)
    return json.loads(answer.strip().splitlines()[-1])


async def write_file(records: Path, target: Path, *, limits: Limits = DEFAULT_LIMITS) -> None:
    """Write the records of an exported model as an IFC file at ``target``."""
    command = [sys.executable, "-m", "ifc_db.writer", str(records), str(target), "--memory-mb", str(limits.memory_mb)]
    await run_worker(command, "writing the file", limits.timeout_seconds)


async def check_ids(source: Path, ids_files: list[Path], *, limits: Limits = DEFAULT_LIMITS) -> dict[str, Any]:
    """Check ``source`` against the IDS files ``ids_files``. Returns the report of :func:`ifc_db.ids.report_of`: the
    issues, each with the index of its IDS, the IDS files that could not be read, and a summary of every specification."""
    _check_size(source, limits)
    paths = [str(source), *(str(path) for path in ids_files)]
    command = [sys.executable, "-m", "ifc_db.ids", "--memory-mb", str(limits.memory_mb), "--", *paths]
    # The check exits with 1 when something failed, which is an answer like any other.
    answer = await run_worker(command, "the IDS check", limits.timeout_seconds, answers=(0, 1))
    return json.loads(answer.strip().splitlines()[-1])


async def import_file(
    graph: Graph,
    source: Path,
    model_id: str,
    *,
    lossless: bool = True,
    include_geometry: bool = False,
    geometry_in_blocks: bool = False,
    limits: Limits = DEFAULT_LIMITS,
) -> dict[str, Any]:
    """Convert ``source`` and load it into the graph as the model ``model_id``, which must not exist yet.

    The ``Model`` node is ``running`` while it loads and ``done`` with its counts afterwards. If anything fails, what
    was loaded is taken out again and then the model is ``failed``, with the error, and the error goes on to the
    caller. What failed may be the database's memory, so the loaded part goes a few blocks or nodes at a time, and a
    step that is refused is tried again a few times. If it cannot all be taken out, the model's error says so too.
    Returns the model's properties."""
    rows = await graph.run(
        "MERGE (m:Model {id: $id}) ON CREATE SET m.format = 'step', m.form_version = $form, m.state = 'running', "
        "m.running_at = $now, m.file_name = $name "
        "RETURN m.state AS state, m.running_at = $now AS new",
        id=model_id,
        form=FORM_VERSION,
        now=_now(),
        name=source.name,
    )
    if not rows or not rows[0]["new"]:
        raise ValueError(f"the model {model_id!r} exists already")
    try:
        with tempfile.TemporaryDirectory(prefix="ifc-db-") as tmp:
            records = Path(tmp) / "records.jsonl"
            header = await convert_file(
                source,
                records,
                lossless=lossless,
                include_geometry=include_geometry,
                geometry_in_blocks=geometry_in_blocks,
                limits=limits,
            )
            counts = await import_records(graph, model_id, records)
    except Exception as exc:
        error = _error(exc)
        try:
            backend = as_backend(graph)
            while await _patiently(lambda: backend.delete_some(model_id, CLEANUP_BATCH)):
                pass
        except Exception as left:
            error += f"; then what was loaded could not all be taken out, and parts of it are left: {_error(left)}"
        try:
            await _patiently(
                lambda: graph.run(
                    "MATCH (m:Model {id: $id}) SET m.state = 'failed', m.failed_at = $now, m.error = $error "
                    "REMOVE m.imported_at",
                    id=model_id,
                    now=_now(),
                    error=error,
                )
            )
        except Exception as unmarked:
            exc.add_note(f"The model could not be marked failed: {_error(unmarked)}")
        raise
    fields = {
        "schema": header.get("schema"),
        "ifc_project_guid": header.get("ifc_project_guid"),
        "entities": counts["nodes"],
        "relationships": counts["relationships"],
        "skipped": header.get("skipped", 0),
        "lossless": header.get("lossless", False),
        "geometry": header.get("geometry"),
        "ifc_header": header.get("ifc_header"),
        "done_at": _now(),
    }
    await graph.run("MATCH (m:Model {id: $id}) SET m.state = 'done', m += $fields", id=model_id, fields=fields)
    return {"id": model_id, "state": "done", **fields}


def _error(exc: Exception) -> str:
    return f"{type(exc).__name__}: {exc}"[:500]


async def _patiently(step: Callable[[], Awaitable[T]]) -> T:
    """A step of the cleanup, tried again a few times, waiting twice as long each time, since a database at its memory
    limit refuses at first and has room again once its garbage is collected."""
    attempt = 0
    while True:
        try:
            return await step()
        except Exception:
            attempt += 1
            if attempt == CLEANUP_ATTEMPTS:
                raise
            await asyncio.sleep(0.25 * 2**attempt)


async def export_file(graph: Graph, model_id: str, target: Path, *, limits: Limits = DEFAULT_LIMITS) -> int:
    """Write the model ``model_id`` back as an IFC file at ``target``. Returns the number of instances written."""
    with tempfile.TemporaryDirectory(prefix="ifc-db-") as tmp:
        records = Path(tmp) / "records.jsonl"
        instances = await export_records(graph, model_id, records)
        await write_file(records, target, limits=limits)
    return instances
