# This file was generated with the assistance of an AI coding tool.
"""The JavaScript twin in ``js/`` against the Python it twins, on the same files.

Node runs ``js/cli.js`` once for all of it. For every fixture, and a file with every kind of value, in each of the three
forms: the records of the conversion, line by line; the graph the importer makes of them, node by node and edge by edge,
also against the snapshots of what Neo4j holds; the path that names every node, what no GlobalId reaches, and where
each of those paths and a few hundred others lead, or the error they give. Then pairs of files, the same model and
not, compared by both. The Python graph is the importer's, through a backend in memory that does what the Cypher one
does. Without Node the tests are skipped.
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import re
import shutil
import subprocess
from collections.abc import Collection, Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest

from ifc_db.backends.base import Backend, Head
from ifc_db.convert import write_jsonl
from ifc_db.importer import import_records
from ifc_db.lossless import decode_block
from ifc_db.paths import PathError, attribute_name, canonical_path, resolve, unreachable
from ifc_db.records import Block, NewEntity, Reference
from ifc_db.step import statements_of
from tests.conftest import FIXTURES_DIR

pytest.importorskip("ifcopenshell", reason="IfcOpenShell is not installed")
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="Node is not installed")

ROOT = Path(__file__).resolve().parent.parent
CLI = ROOT / "js" / "cli.js"
FORMS: dict[str, dict[str, bool]] = {
    "skeleton": {},
    "nodes": {"include_geometry": True},
    "blocks": {"geometry_in_blocks": True},
}
MODEL = "m"
SNAPSHOTS = FIXTURES_DIR / "snapshots"
_STRING_OR_OTHER = re.compile(rb"'(?:[^']|'')*'|[^']+")
_ID = re.compile(rb"#(\d+)")


class MemoryBackend(Backend):
    """One model in memory, as the Cypher backend keeps it in Neo4j: what the importer adds and the paths read."""

    name = "memory"

    def __init__(self) -> None:
        self.record: dict[str, Any] | None = None
        self.nodes: dict[int, tuple[list[str], dict[str, Any]]] = {}
        self.references: list[Reference] = []
        self.blocks: list[Block] = []

    async def model(self, model_id: str) -> dict[str, Any] | None:
        return self.record

    async def models(self) -> list[dict[str, Any]]:
        raise NotImplementedError

    async def start_import(self, model_id: str, form_version: int) -> None:
        self.record = {"id": model_id, "format": "step", "form_version": form_version}

    async def set_facts(self, model_id: str, facts: Mapping[str, Any]) -> None:
        assert self.record is not None
        for key, value in facts.items():
            if value is None:
                self.record.pop(key, None)
            else:
                self.record[key] = value

    async def add_entities(self, model_id: str, entities: Sequence[NewEntity]) -> None:
        for entity in entities:
            props = {key: value for key, value in entity.props.items() if value is not None}
            props.update(id=f"{model_id}:{entity.step}", step_id=entity.step, model_id=model_id)
            props.update({key: [list(row) for row in rows] for key, rows in entity.points.items()})
            self.nodes[entity.step] = (["Entity", *entity.labels], props)

    async def add_blocks(self, model_id: str, blocks: Sequence[Block]) -> None:
        self.blocks += blocks

    async def add_references(self, model_id: str, references: Sequence[Reference]) -> None:
        self.references += references

    async def link_project(self, model_id: str) -> None:
        pass

    def _head(self, step: int) -> Head:
        labels, props = self.nodes[step]
        return Head(step, props.get("ifc_class"), frozenset(labels), props.get("GlobalId"))

    async def steps(self, model_id: str) -> list[int]:
        return list(self.nodes)

    async def entity_page(self, model_id: str, steps: Sequence[int]) -> list[tuple[int, dict[str, Any], list[Any]]]:
        wanted = set(steps)
        found: dict[int, list[Any]] = {step: [] for step in wanted if step in self.nodes}
        for reference in self.references:
            if reference.a in found and reference.position is not None:
                found[reference.a].append([reference.type, reference.position, reference.b])
        return [(step, dict(self.nodes[step][1]), references) for step, references in found.items()]

    async def block_sizes(self, model_id: str) -> dict[int, int]:
        return {block.first: block.instances for block in self.blocks}

    async def block_text(self, model_id: str, first: int) -> str:
        return next(block.text for block in self.blocks if block.first == first)

    async def heads(self, model_id: str, steps: Sequence[int] | None = None) -> list[Head]:
        return [self._head(step) for step in (self.nodes if steps is None else steps) if step in self.nodes]

    async def heads_by_global_id(self, model_id: str, global_id: str) -> list[Head]:
        return [self._head(step) for step, (_labels, props) in self.nodes.items() if props.get("GlobalId") == global_id]

    async def references_from(
        self, model_id: str, steps: Sequence[int], types: Collection[str] | None = None
    ) -> list[tuple[Reference, Head]]:
        wanted = set(steps)
        return [
            (reference, self._head(reference.b))
            for reference in self.references
            if reference.a in wanted and (types is None or reference.type in types)
        ]

    async def references_to(self, model_id: str, steps: Sequence[int]) -> list[tuple[Reference, Head]]:
        wanted = set(steps)
        return [(reference, self._head(reference.a)) for reference in self.references if reference.b in wanted]

    async def edges(self, model_id: str) -> list[tuple[int, int]]:
        return [(reference.a, reference.b) for reference in self.references]

    async def into_blocks(self, model_id: str, label: str | None = None) -> list[tuple[Head, dict[str, Any]]]:
        found = []
        for step, (labels, props) in self.nodes.items():
            kept = {key: value for key, value in props.items() if key.endswith("__step")}
            if kept and (label is None or label in labels):
                found.append((self._head(step), kept))
        return found

    async def delete_blocks(self, model_id: str) -> None:
        raise NotImplementedError

    async def delete_entities(self, model_id: str) -> int:
        raise NotImplementedError

    async def delete_record(self, model_id: str, *, keep: bool) -> None:
        raise NotImplementedError

    async def count_products(self, model_id: str, products: Sequence[Mapping[str, Any]]) -> int:
        raise NotImplementedError

    async def clear_spatial(self, model_id: str) -> None:
        raise NotImplementedError

    async def set_boxes(self, model_id: str, boxes: Sequence[Mapping[str, Any]]) -> None:
        raise NotImplementedError

    async def set_meshes(self, model_id: str, meshes: Sequence[Mapping[str, Any]]) -> None:
        raise NotImplementedError

    async def refresh_indexes(self) -> None:
        raise NotImplementedError

    async def overlapping_boxes(
        self, model_id: str, other_model_id: str, *, clearance: float, exclude: Sequence[str]
    ) -> list[dict[str, Any]]:
        raise NotImplementedError

    async def delete_nodes(self, model_id: str, steps: Sequence[int]) -> None:
        raise NotImplementedError

    async def delete_inverses_to(self, model_id: str, steps: Sequence[int]) -> int:
        raise NotImplementedError


def run_js(jobs: list[dict[str, Any]]) -> list[Any]:
    assert NODE is not None
    done = subprocess.run(  # noqa: S603 - Node, and the twin's own script, on the test's own files
        [NODE, str(CLI)], input=json.dumps(jobs), capture_output=True, text=True, encoding="utf-8", timeout=600
    )
    assert done.returncode == 0, done.stderr
    answers = json.loads(done.stdout)
    assert len(answers) == len(jobs)
    return answers


def _error(exc: Exception) -> dict[str, str]:
    return {"error": type(exc).__name__, "message": str(exc)}


def _probes(backend: MemoryBackend, paths: dict[str, Any]) -> list[tuple[str, str]]:
    """The canonical paths, and from every instance with a GlobalId a step along each of its relationships at a few
    positions, a step that is no relationship, and a few that are no paths."""
    probes = [(found["global_id"], found["path"]) for found in paths.values() if "global_id" in found]
    for step, (_labels, props) in backend.nodes.items():
        global_id = props.get("GlobalId")
        if not isinstance(global_id, str):
            continue
        types = sorted({reference.type for reference in backend.references if reference.a == step})
        kept = sorted(key[: -len("__step")] for key in props if key.endswith("__step"))
        for name in [attribute_name(t) for t in types] + kept:
            probes += [
                (global_id, name),
                (global_id, f"{name}[1]"),
                (global_id, f"{name}[0][0]"),
                (global_id, f"{name}[9]"),
            ]
            probes += [(global_id, f"{name}.StyledByItem"), (global_id, f"{name}.Items.StyledByItem[0].Styles")]
        probes += [(global_id, "NoSuchAttribute"), (global_id, "Name"), (global_id, "Items["), (global_id, "")]
    probes += [("no such GlobalId", ""), ("x", "a." * 40 + "b")]
    return probes


async def _python(path: Path, form: str, tmp: Path) -> dict[str, Any]:
    """What Python gives for a file in a form: its records, its graph and its paths."""
    out = tmp / f"{path.stem}-{form}.jsonl"
    try:
        write_jsonl(path, out, lossless=True, **FORMS[form])
    except Exception as exc:
        return {"records": _error(exc)}
    backend = MemoryBackend()
    await import_records(backend, MODEL, out)
    paths: dict[str, Any] = {}
    in_blocks = [step for block in backend.blocks for step, _line in statements_of(decode_block(block.text))]
    for step in [*backend.nodes, *in_blocks]:
        try:
            paths[str(step)] = await canonical_path(backend, MODEL, step)
        except PathError as exc:
            paths[str(step)] = _error(exc)
    probes = _probes(backend, paths)
    resolved: list[Any] = []
    for global_id, text in probes:
        try:
            resolved.append(await resolve(backend, MODEL, global_id, text))
        except PathError as exc:
            resolved.append(_error(exc))
    return {
        "records": out.read_text(encoding="utf-8").splitlines(),
        "backend": backend,
        "paths": paths,
        "unreachable": await unreachable(backend, MODEL),
        "probes": probes,
        "resolved": resolved,
    }


def _every_kind_of_value(tmp: Path) -> Path:
    from tests.test_lossless import COMMENTS_AND_LAYOUT, EVERY_KIND_OF_VALUE, RAW_BYTES, exchange

    path = tmp / "every_kind_of_value.ifc"
    path.write_bytes(exchange(*EVERY_KIND_OF_VALUE, *RAW_BYTES, *COMMENTS_AND_LAYOUT))
    return path


@pytest.fixture(scope="module")
def both(tmp_path_factory: pytest.TempPathFactory) -> dict[tuple[str, str], dict[str, Any]]:
    """For each file and form, what Python gives and what the twin gives."""
    tmp = tmp_path_factory.mktemp("twin")
    files = [*sorted(FIXTURES_DIR.glob("*.ifc")), _every_kind_of_value(tmp)]
    python = {(path.name, form): asyncio.run(_python(path, form, tmp)) for path in files for form in FORMS}
    jobs: list[dict[str, Any]] = []
    for path in files:
        for form in FORMS:
            found = python[(path.name, form)]
            common = {"file": str(path), "form": form, "model": MODEL}
            jobs += [{"kind": "records", **common}, {"kind": "graph", **common}]
            jobs.append({"kind": "paths", **common, "resolve": found.get("probes", [])})
    answers = iter(run_js(jobs))
    for path in files:
        for form in FORMS:
            found = python[(path.name, form)]
            found["js_records"], found["js_graph"], found["js_paths"] = next(answers), next(answers), next(answers)
    return python


def _cases() -> list[tuple[str, str]]:
    return [(path.name, form) for path in sorted(FIXTURES_DIR.glob("*.ifc")) for form in FORMS] + [
        ("every_kind_of_value.ifc", form) for form in FORMS
    ]


CASES = pytest.mark.parametrize(("name", "form"), _cases())


def _without_block_text(line: str) -> tuple[str, bytes | None]:
    record = json.loads(line)
    if record.get("t") != "g":
        return line, None
    return json.dumps({**record, "text": None}), decode_block(record["text"])


@CASES
def test_the_records_are_the_same_line_by_line(both: dict[Any, Any], name: str, form: str) -> None:
    found = both[(name, form)]
    python, js = found["records"], found["js_records"]
    if isinstance(python, dict):
        assert js == python
        return
    assert isinstance(js, list), js
    assert len(js) == len(python)
    for ours, theirs in zip(python, js, strict=True):
        assert _without_block_text(theirs) == _without_block_text(ours)


def _python_graph(backend: MemoryBackend) -> dict[str, Any]:
    record = {key: value for key, value in (backend.record or {}).items() if key != "imported_at"}
    nodes = [{"id": props["id"], "labels": labels, "props": props} for labels, props in backend.nodes.values()]
    edges = [
        {
            "source": f"{MODEL}:{reference.a}",
            "target": f"{MODEL}:{reference.b}",
            "type": reference.type,
            "props": {} if reference.position is None else {"position": reference.position},
        }
        for reference in backend.references
    ]
    blocks = [
        {"id": f"{MODEL}:{block.first}", "first_step": block.first, "instances": block.instances}
        for block in backend.blocks
    ]
    return {"model": record, "nodes": nodes, "edges": edges, "blocks": blocks}


@CASES
def test_the_graph_is_the_same_node_by_node_and_edge_by_edge(both: dict[Any, Any], name: str, form: str) -> None:
    found = both[(name, form)]
    if "backend" not in found:
        pytest.skip("the file does not convert")
    python, js = _python_graph(found["backend"]), found["js_graph"]
    assert json.dumps(js["model"], sort_keys=True) == json.dumps(python["model"], sort_keys=True)
    assert len(js["nodes"]) == len(python["nodes"])
    for ours, theirs in zip(python["nodes"], js["nodes"], strict=True):
        assert json.dumps(theirs) == json.dumps(ours), "the same node, labels and properties in the same order"
    assert len(js["edges"]) == len(python["edges"])
    for ours, theirs in zip(python["edges"], js["edges"], strict=True):
        assert theirs == ours
    for ours, theirs, block in zip(python["blocks"], js["blocks"], found["backend"].blocks, strict=True):
        assert {key: theirs[key] for key in ours} == ours
        assert theirs["statements"].encode("latin-1") == decode_block(block.text)


def _snapshot_value(value: Any) -> Any:
    """A list of points as the snapshot of Neo4j has it."""
    if isinstance(value, list) and value and all(isinstance(row, list) and len(row) in (2, 3) for row in value):
        if all(type(item) is float for row in value for item in row):
            return [{"srid": 9157 if len(row) == 3 else 7203, "point": row} for row in value]
    return value


@CASES
def test_the_graph_is_what_the_database_holds(both: dict[Any, Any], name: str, form: str) -> None:
    snapshot = SNAPSHOTS / f"{Path(name).stem}-{form}.json"
    if not snapshot.exists():
        pytest.skip("no snapshot of this file")
    expected = json.loads(snapshot.read_text(encoding="utf-8"))
    js = both[(name, form)]["js_graph"]
    nodes = {
        f"Entity {node['id']}": {
            "labels": sorted(node["labels"]),
            "properties": {key: _snapshot_value(value) for key, value in node["props"].items()},
        }
        for node in js["nodes"]
    }
    entities = {key: value for key, value in expected["graph"]["nodes"].items() if key.startswith("Entity ")}
    assert json.dumps(nodes, sort_keys=True) == json.dumps(entities, sort_keys=True)
    relationships = sorted(
        json.dumps(
            [f"Entity {edge['source']}", edge["type"], edge["props"], f"Entity {edge['target']}"], sort_keys=True
        )
        for edge in js["edges"]
    )
    between = [line for line in expected["graph"]["relationships"] if line.count('"Entity ') == 2]
    assert relationships == between
    paths = both[(name, form)]["js_paths"]
    assert {key: None if "error" in value else value for key, value in paths["paths"].items()} == expected["paths"]
    assert paths["unreachable"] == expected["unreachable"]


@CASES
def test_the_paths_are_the_same(both: dict[Any, Any], name: str, form: str) -> None:
    found = both[(name, form)]
    if "backend" not in found:
        pytest.skip("the file does not convert")
    js = found["js_paths"]
    assert js["paths"] == found["paths"]
    assert js["unreachable"] == found["unreachable"]
    assert len(js["resolved"]) == len(found["resolved"])
    for probe, ours, theirs in zip(found["probes"], found["resolved"], js["resolved"], strict=True):
        assert theirs == ours, probe


# ---- the same model?


def _renumbered(data: bytes, offset: int) -> bytes:
    """The file with every id moved by ``offset`` and the instances in the other order."""
    head, rest = data.split(b"DATA;", 1)
    body, tail = rest.split(b"ENDSEC;", 1)
    lines = [line for line in body.splitlines() if line.strip()]

    def moved(line: bytes) -> bytes:
        return b"".join(
            part if part.startswith(b"'") else _ID.sub(lambda m: b"#%d" % (int(m.group(1)) + offset), part)
            for part in _STRING_OR_OTHER.findall(line)
        )

    return head + b"DATA;\n" + b"\n".join(moved(line) for line in reversed(lines)) + b"\nENDSEC;" + tail


def _pairs(tmp: Path) -> list[tuple[str, Path, Path]]:
    pairs: list[tuple[str, Path, Path]] = []
    files = [*sorted(FIXTURES_DIR.glob("*.ifc")), _every_kind_of_value(tmp)]
    for path in files:
        data = path.read_bytes()
        variants = {
            "itself": data,
            "renumbered": _renumbered(data, 1000),
            "another header": data.replace(b"FILE_NAME('", b"FILE_NAME('x", 1),
            "a value changed": data.replace(b"0.,0.,0.", b"0.,0.,1.", 1).replace(b"'Wall", b"'wall", 1),
            "one instance less": data.replace(
                data[data.index(b"\n#") + 1 : data.index(b";", data.index(b"\n#")) + 2], b"", 1
            ),
            "another schema": data.replace(b"FILE_SCHEMA(('IFC4'))", b"FILE_SCHEMA(('IFC2X3'))", 1),
            "cut short": data[: len(data) // 2],
        }
        for label, variant in variants.items():
            other = tmp / f"{path.stem}-{label.replace(' ', '-')}.ifc"
            other.write_bytes(variant)
            pairs += [(f"{path.name} and {label}", path, other), (f"{label} and {path.name}", other, path)]
    styles = FIXTURES_DIR / "spatial.ifc"
    swapped = tmp / "swapped.ifc"
    swapped.write_bytes(_swapped_set_members(styles.read_bytes()))
    pairs.append(("a SET in another order", styles, swapped))
    turned = tmp / "turned.ifc"
    turned.write_bytes(styles.read_bytes().replace(b"$,#20,(#22));", b"$,#22,(#20));", 1))
    pairs += [("an aggregation turned round", styles, turned), ("an aggregation turned round", turned, styles)]
    return pairs


def _swapped_set_members(data: bytes) -> bytes:
    """The elements of the first containment the other way round, a SET, so the same model."""
    found = re.search(rb"IFCRELCONTAINEDINSPATIALSTRUCTURE\([^;]*?,\((#\d+(?:,#\d+)+)\),#\d+\);", data)
    assert found is not None
    members = found.group(1).split(b",")
    return data[: found.start(1)] + b",".join(reversed(members)) + data[found.end(1) :]


def test_the_same_model_is_the_same_answer(tmp_path: Path) -> None:
    from ifc_db.equivalence import compare

    pairs = _pairs(tmp_path)
    answers = run_js([{"kind": "compare", "first": str(first), "second": str(second)} for _, first, second in pairs])
    for (label, first, second), theirs in zip(pairs, answers, strict=True):
        ours = compare(first.read_bytes(), second.read_bytes()).to_dict()
        assert theirs == json.loads(json.dumps(ours)), label


# ---- the tables


def test_the_tables_are_those_of_ifcopenshell() -> None:
    spec = importlib.util.spec_from_file_location("make_tables", ROOT / "js" / "make_tables.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    written = (ROOT / "js" / "ifc-db-tables.js").read_text(encoding="utf-8")
    assert written == module.tables_text(), "write them anew with: uv run python js/make_tables.py"
