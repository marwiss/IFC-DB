# This file was generated with the assistance of an AI coding tool.
"""What an ``ifcopenshell.file`` holds, as JSON, so that a model built from the graph can be compared with IfcOpenShell's
own reading of the file: :func:`dump` is a task for ``ifc_db.ifcopenshell_file``, and
``python -m tests.ifcopenshell_dump IFC...`` gives the same for files that IfcOpenShell opens, in a process of its own."""

from __future__ import annotations

import json
import sys
from typing import Any

HEADER = ("file_description", "file_name", "file_schema")


def described(value: Any) -> Any:
    """A value as JSON: an instance by its id, a typed value with its type, and a REAL by its bits."""
    import ifcopenshell

    if isinstance(value, ifcopenshell.entity_instance):
        return {"#": value.id()} if value.id() else {value.is_a(): described(value.wrappedValue)}
    if isinstance(value, tuple):
        return [described(item) for item in value]
    if isinstance(value, float):
        return {"r": value.hex()}
    return value


def dump(model: Any, _arguments: Any = None) -> dict[str, Any]:
    """The header, and each instance's class and attributes by its id."""
    header = {name: [described(value) for value in getattr(model.header, name)] for name in HEADER}
    instances = {str(entity.id()): [entity.is_a(), *map(described, entity)] for entity in model}
    return {"header": header, "instances": instances}


if __name__ == "__main__":
    import ifcopenshell

    from ifc_db.worker import keep_stdout_for_the_answer

    keep_stdout_for_the_answer()
    sys.stdout.write(json.dumps([dump(ifcopenshell.open(path)) for path in sys.argv[1:]]) + "\n")
