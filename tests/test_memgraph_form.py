# This file was generated with the assistance of an AI coding tool.
"""Memgraph's richer form without a database: what is kept as it is, what stays text, and how it reads back."""

from __future__ import annotations

import json

from ifc_db.backends.memgraph import holds, neo4j_form, rich_entity
from ifc_db.records import NewEntity

ROWS = [[1, 2, 3], [3, 2, 1]]
TAGGED_LIST = json.dumps([{"t": "IFCLABEL", "v": ["p"]}, {"t": "IFCREAL", "v": [1.5]}])
STAYS = {
    "Large": json.dumps([{"d": 2**70}]),  # an integer beyond 64 bits
    "Nul": json.dumps(["a\x00b"]),  # NUL
    "Half": json.dumps(["\ud83d"]),  # half of a surrogate pair
    "Word": json.dumps("NOTDEFINED"),  # a string, which is no list or map
    "Spaced": '[{"v": [1.5], "t": "IFCREAL"}]',  # text that is not the JSON it would be written back as
}


def _entity() -> NewEntity:
    props: dict = {"ifc_class": "IfcTriangulatedFaceSet", "CoordIndex": json.dumps(ROWS), "Name": "a"}
    props |= {"ListValues": TAGGED_LIST, "ListValues__type": "$json", "ifc_args": json.dumps([1, None, {"r": 0}])}
    for key, text in STAYS.items():
        props |= {key: text, f"{key}__type": "$json"}
    return NewEntity(1, ("IfcTriangulatedFaceSet",), props, {}, {"CoordIndex": ROWS})


def test_nested_lists_and_the_lists_and_maps_of_tagged_json_are_kept_as_they_are() -> None:
    entity = _entity()
    rich = rich_entity(entity)
    assert rich.props["CoordIndex"] == ROWS
    assert rich.props["ListValues"] == json.loads(TAGGED_LIST)
    assert rich.props["ifc_args"] == [1, None, {"r": 0}], "a null in a list, which Memgraph keeps"
    assert {key: rich.props[key] for key in STAYS} == STAYS, "what Memgraph might not keep stays text"
    assert rich.props["Name"] == "a" and entity.props["CoordIndex"] == json.dumps(ROWS), "the entity is left as it was"


def test_what_is_read_back_is_neo4js_form_byte_for_byte() -> None:
    entity = _entity()
    assert neo4j_form(rich_entity(entity).props) == entity.props
    points = [(0.0, 1.0), (2.0, 3.0)]  # a list of points comes back as tuples, and stays a list of points
    plain = {"CoordList": points, "Coordinates": [1.0, 2.0], "Name": "[[1]]", "Name__type": "IFCLABEL"}
    assert neo4j_form(plain) == plain
    assert neo4j_form({"PredefinedType": {"__type": "mg_enum", "__value": "IfcWallTypeEnum::STANDARD"}}) == {
        "PredefinedType": "STANDARD"
    }


def test_what_memgraph_holds_as_it_is() -> None:
    assert holds([[1, -(2**63), 2**63 - 1], [True, 0.5, -0.0, "å 😀", None], {"t": "x", "v": [], "n": None}])
    assert not any(holds(value) for value in ([2**63], [float("nan")], ["\x00"], {"t": "\ud83d"}, [(1, 2)]))
