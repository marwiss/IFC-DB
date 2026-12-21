# This file was generated with the assistance of an AI coding tool.
"""Write ``js/ifc-db-tables.js``, what the JavaScript twin knows of the schemas: ``uv run python js/make_tables.py``.

The twin has no IfcOpenShell, so the schema tables that ``ifc_db.schema`` reads from IfcOpenShell are written out here,
for IFC2X3, IFC4 and IFC4X3_ADD2, the schemas IfcOpenShell has. Per class: its supertype, the attributes it declares
itself, which of all its attributes are derived, and the inverse attributes it declares itself; a class has its
supertype's attributes and inverse attributes first, as IfcOpenShell gives them, which is checked here. Per defined
type: its aggregates and its leaf. Also the upper halves of ISO 8859-1 to 9, for the ``\\P`` and ``\\S`` escapes of
a STEP string, as Python decodes them. A test checks that the file is up to date.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

SCHEMAS = ("IFC2X3", "IFC4", "IFC4X3_ADD2")
OUT = Path(__file__).resolve().parent / "ifc-db-tables.js"


def _shape(kinds: tuple[str, ...], leaf: str) -> str:
    return " ".join((*kinds, leaf))


def schema_table(name: str) -> dict[str, Any]:
    from ifcopenshell import ifcopenshell_wrapper

    from ifc_db.schema import Schema

    wrapper = ifcopenshell_wrapper.schema_by_name(name)
    schema = Schema(name)
    entities: dict[str, Any] = {}
    for entity in sorted(wrapper.entities(), key=lambda entity: entity.name()):
        keyword = entity.name().upper().encode("ascii")
        attributes = schema.attributes(keyword) or ()
        supertype = entity.supertype()
        inherited = len(supertype.all_attributes()) if supertype else 0
        if [a.name for a in attributes[inherited:]] != [a.name() for a in entity.attributes()]:
            raise SystemExit(f"{name} {entity.name()}: the attributes are not the supertype's and its own")
        inverses = [(i.name(), i.entity_reference().name()) for i in entity.all_inverse_attributes()]
        above = (
            [(i.name(), i.entity_reference().name()) for i in supertype.all_inverse_attributes()] if supertype else []
        )
        own_inverses = list(entity.inverse_attributes())
        if inverses != above + [(i.name(), i.entity_reference().name()) for i in own_inverses]:
            raise SystemExit(f"{name} {entity.name()}: the inverses are not the supertype's and its own")
        own = [[a.name, _shape(a.kinds, a.leaf), *([a.points] if a.points else [])] for a in attributes[inherited:]]
        derived = [position for position, attribute in enumerate(attributes) if attribute.derived]
        entities[entity.name()] = [
            supertype.name() if supertype else 0,
            own,
            derived,
            [[i.name(), i.attribute_reference().name(), i.entity_reference().name()] for i in own_inverses],
        ]
    types: dict[str, str] = {}
    for declaration in sorted(wrapper.declarations(), key=lambda declaration: declaration.name()):
        if declaration.as_type_declaration():
            shape = schema.defined_type(declaration.name().upper().encode("ascii"))
            if shape is None:
                raise SystemExit(f"{name} {declaration.name()}: a type declaration without a shape")
            types[declaration.name()] = _shape(*shape)
    return {"entities": entities, "types": types}


def code_pages() -> dict[str, str]:
    """Bytes 0x80 to 0xFF of ISO 8859-1 to 9, as Python decodes them with ``replace``."""
    return {
        str(page): "".join(bytes((byte,)).decode(f"iso-8859-{page}", "replace") for byte in range(0x80, 0x100))
        for page in range(1, 10)
    }


def tables_text() -> str:
    lines = [
        "// This file was generated with the assistance of an AI coding tool.",
        "// SPDX-License-Identifier: AGPL-3.0-or-later",
        "// Written by js/make_tables.py from IfcOpenShell's schemas; do not edit it by hand.",
        "// Per schema: entities {name: [supertype or 0, own attributes [name, 'aggregates... leaf', points?],",
        "// positions of the derived attributes, own inverse attributes [name, attribute, referring class]]},",
        "// types {name: 'aggregates... leaf'}. codePages: bytes 0x80-0xFF of ISO 8859-1 to 9.",
        "(function (root, tables) {",
        "  'use strict';",
        "  if (typeof module === 'object' && module.exports) module.exports = tables;",
        "  else root.IfcDbTables = tables;",
        "})(typeof globalThis !== 'undefined' ? globalThis : this, {",
        "  schemas: {",
    ]
    for name in SCHEMAS:
        table = schema_table(name)
        lines.append(f"    {name}: {{")
        lines.append("      entities: {")
        lines += [
            f"        {key}: {json.dumps(value, separators=(',', ':'))}," for key, value in table["entities"].items()
        ]
        lines.append("      },")
        lines.append("      types: {")
        lines += [f"        {key}: {json.dumps(value)}," for key, value in table["types"].items()]
        lines.append("      },")
        lines.append("    },")
    lines.append("  },")
    lines.append("  codePages: {")
    lines += [f"    {page}: {json.dumps(text)}," for page, text in code_pages().items()]
    lines.append("  },")
    lines.append("});")
    return "\n".join(lines) + "\n"


def main() -> int:
    OUT.write_text(tables_text(), encoding="utf-8", newline="\n")
    sys.stdout.write(f"wrote {OUT}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
