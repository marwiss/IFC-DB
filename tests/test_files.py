# This file was generated with the assistance of an AI coding tool.
"""What the caller of a worker is told when the worker runs out of memory or the file is too large."""

from __future__ import annotations

import importlib
import json
import sys
from pathlib import Path
from typing import Any

import pytest

from ifc_db import files
from ifc_db.convert import ConversionError, convert
from ifc_db.files import ConversionFailed, Limits, check_ids, convert_file, run_worker
from ifc_db.schema import Schema
from ifc_db.step import StepError
from tests.conftest import FIXTURES_DIR

MODEL = FIXTURES_DIR / "three_walls_gtin.ifc"

# A worker that fails the way the measurements saw workers fail under a memory limit too low (UL minne.md).
FAKE = """
import json, os, signal, sys
how = sys.argv[1]
if how == "signal":
    os.kill(os.getpid(), signal.SIGSEGV)
elif how == "openblas":
    sys.stderr.write("OpenBLAS error: Memory allocation still failed after 10 retries, giving up.\\n")
    sys.exit(1)
elif how == "memory":
    sys.stderr.write(json.dumps({"error": "MemoryError: "}) + "\\n")
    sys.exit(4)
elif how == "traceback":
    raise MemoryError
elif how == "import":
    sys.stderr.write(json.dumps({"error": "ImportError: libfoo.so: failed to map segment from shared object"}) + "\\n")
    sys.exit(4)
elif how == "answer-with-warning":
    print(json.dumps({"problems": 1}))
    sys.stderr.write("OpenBLAS WARNING - could not determine the L2 cache size on this system, assuming 256k\\n")
    sys.stderr.write("MemoryError was caught and is in the answer\\n")
    sys.exit(2)
elif how == "other":
    sys.stderr.write(json.dumps({"error": "the file is cut short"}) + "\\n")
    sys.exit(3)
elif how == "environment":
    print(json.dumps({key: os.environ.get(key) for key in ("OPENBLAS_NUM_THREADS", "MALLOC_ARENA_MAX")}))
"""


@pytest.fixture
def fake(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The command of the fake worker, with the memory limit counted as it is on POSIX."""
    monkeypatch.setattr(files, "_RLIMIT", True)
    script = tmp_path / "fake_worker.py"
    script.write_text(FAKE, encoding="utf-8")
    return [sys.executable, "-I", str(script)]


@pytest.mark.parametrize(
    ("how", "cause"),
    [
        ("openblas", "OpenBLAS error: Memory allocation still failed"),
        ("memory", "MemoryError"),
        ("traceback", "MemoryError"),
        ("import", "ImportError while it loads its libraries"),
    ],
)
async def test_running_out_of_memory_under_the_limit_says_so(fake: list[str], how: str, cause: str) -> None:
    with pytest.raises(
        ConversionFailed, match=rf"^the conversion ran out of memory under its limit of 512 MB \({cause}"
    ):
        await run_worker([*fake, how, "--memory-mb", "512"], "the conversion", 60)


@pytest.mark.skipif(sys.platform == "win32", reason="a process on Windows does not end by a signal")
async def test_a_signal_under_the_limit_is_running_out_of_memory(fake: list[str]) -> None:
    with pytest.raises(
        ConversionFailed, match=r"^the geometry ran out of memory under its limit of 640 MB \(ended by SIGSEGV\)"
    ):
        await run_worker([*fake, "signal", "--memory-mb", "640"], "the geometry", 60)
    with pytest.raises(ConversionFailed, match=r"^the geometry failed: ended by SIGSEGV$"):
        await run_worker([*fake, "signal"], "the geometry", 60)


async def test_an_exit_code_that_is_an_answer_is_none_when_memory_ran_out(fake: list[str]) -> None:
    # The checks answer with 1 too, and OpenBLAS and an uncaught MemoryError exit with 1.
    for how in ("openblas", "traceback"):
        with pytest.raises(ConversionFailed, match="ran out of memory under its limit of 256 MB"):
            await run_worker([*fake, how, "--memory-mb", "256"], "the IDS check", 60, answers=(0, 1))


async def test_an_answer_on_stdout_stands_whatever_stderr_says(fake: list[str]) -> None:
    command = [*fake, "answer-with-warning", "--memory-mb", "512"]
    answer = await run_worker(command, "preparing the model", 60, answers=(0, 1, 2))
    assert json.loads(answer) == {"problems": 1}


async def test_without_a_limit_only_a_memory_error_is_running_out_of_memory(fake: list[str]) -> None:
    with pytest.raises(ConversionFailed, match=r"^the conversion ran out of memory \(MemoryError\)$"):
        await run_worker([*fake, "memory"], "the conversion", 60)
    with pytest.raises(ConversionFailed, match=r"^the conversion failed: ImportError: libfoo.so"):
        await run_worker([*fake, "import", "--memory-mb", "0"], "the conversion", 60)


async def test_other_failures_are_told_as_before(fake: list[str]) -> None:
    with pytest.raises(ConversionFailed, match=r"^the conversion failed: the file is cut short$"):
        await run_worker([*fake, "other", "--memory-mb", "512"], "the conversion", 60)


async def test_a_worker_keeps_openblas_to_one_thread_and_malloc_to_two_arenas(
    fake: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("OPENBLAS_NUM_THREADS", raising=False)
    monkeypatch.setenv("MALLOC_ARENA_MAX", "4")
    answer = json.loads(await run_worker([*fake, "environment"], "the conversion", 60))
    assert answer == {"OPENBLAS_NUM_THREADS": "1", "MALLOC_ARENA_MAX": "4"}  # what the caller set stays


async def test_a_file_larger_than_the_limit_is_refused_before_a_worker_starts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def no_worker(*args: object, **kwargs: object) -> str:
        raise AssertionError("a worker started")

    monkeypatch.setattr(files, "run_worker", no_worker)
    large = tmp_path / "large.ifc"
    large.write_bytes(b"ISO-10303-21;\n" + b" " * 2 * 2**20)
    limits = Limits(max_file_mb=1)
    with pytest.raises(ConversionFailed, match=r"^the file is 2\.0 MB, larger than the limit of 1 MB$"):
        await convert_file(large, tmp_path / "records.jsonl", limits=limits)
    with pytest.raises(ConversionFailed, match="larger than the limit of 1 MB"):
        await check_ids(large, [FIXTURES_DIR / "walls.ids"], limits=limits)


class _CannotLoad:
    """An importer that finds IfcOpenShell but cannot load it, as under a memory limit too low for its libraries."""

    def find_spec(self, name: str, *args: object) -> None:
        if name == "ifcopenshell":
            raise ImportError("libifcopenshell.so: failed to map segment from shared object")


def test_not_installed_is_said_only_when_ifcopenshell_is_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "ifcopenshell", None)  # an import of it raises ModuleNotFoundError
    with pytest.raises(ConversionError, match="IfcOpenShell is not installed"):
        next(convert(MODEL))
    with pytest.raises(StepError, match="IfcOpenShell is not installed"):
        Schema("IFC4")
    monkeypatch.delitem(sys.modules, "ifcopenshell")
    monkeypatch.setattr(sys, "meta_path", [_CannotLoad(), *sys.meta_path])
    for load in (lambda: next(convert(MODEL)), lambda: Schema("IFC4")):
        with pytest.raises(ImportError, match="failed to map segment") as raised:
            load()
        assert not isinstance(raised.value, ConversionError | StepError)


@pytest.mark.skipif(sys.platform != "linux", reason="RLIMIT_AS, the memory limit, is measured on Linux")
async def test_a_memory_limit_too_low_for_the_conversion_says_so(tmp_path: Path) -> None:
    pytest.importorskip("ifcopenshell", reason="the ifc-db extra is not installed")
    with pytest.raises(ConversionFailed, match=r"^the conversion ran out of memory under its limit of 128 MB \("):
        await convert_file(MODEL, tmp_path / "records.jsonl", limits=Limits(memory_mb=128))


@pytest.mark.parametrize(
    ("module", "function", "argv", "code"),
    [
        ("equivalence", "compare_files", ["a.ifc", "b.ifc"], 2),
        ("writer", "write_records", ["records.jsonl", "out.ifc"], 3),
        ("gherkin", "report_of", ["a.ifc", "--env", "env"], 2),
    ],
)
def test_a_worker_whose_ifcopenshell_does_not_load_says_so_on_stderr(
    module: str, function: str, argv: list[str], code: int, monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    # Installed, but its libraries do not load, as under a memory limit too low for them: not an answer of 0 or 1.
    worker = importlib.import_module(f"ifc_db.{module}")

    def unloadable(*_args: Any, **_kwargs: Any) -> Any:
        raise ImportError("libIfcGeom.so: failed to map segment from shared object")

    monkeypatch.setattr(worker, function, unloadable)
    assert worker.main(argv) == code
    out, err = capsys.readouterr()
    assert out == ""
    assert json.loads(err)["error"].startswith("ImportError: libIfcGeom.so")
