# This file was generated with the assistance of an AI coding tool.
"""Read and write an ISO 10303-21 exchange file, without IfcOpenShell.

The comparison of two IFC files in ``equivalence.py`` has to see what a file says, and IfcOpenShell does not always
tell. It reads ``.5`` in a list of REALs as nothing, drops bytes above 0x7F from strings and leaves out complex
instances, all without an error, so a loss on the way out could go unseen if it also did the reading. This reader is
small and strict: what it cannot read it refuses.

The writer is the reader's inverse, for a round trip through the graph that has to carry what IfcOpenShell would change.
It writes a REAL in the shortest form that reads back as the same double, and a string in escapes.

A value is one of these:

* ``int``: a reference to the instance with that id.
* ``bytes``: anything else that stands alone, in a canonical form, so that two spellings of a value (``1.`` and
  ``1.0E0``, ``\\X\\E5`` and ``\\X2\\00E5\\X0\\``) are equal and two different values never are. A REAL is kept by
  its bits, so ``-0.`` is not ``0.``, and ``1.`` is not the INTEGER ``1``.
* ``list``: an aggregate.
* ``tuple``: ``(keyword, parameters)``, a typed value such as ``IFCLABEL('x')``.
"""

from __future__ import annotations

import mmap
import re
from array import array
from bisect import bisect_left
from collections.abc import Iterable, Iterator
from itertools import islice, pairwise
from typing import Any, BinaryIO

MAX_NESTING = 32
MAX_INSTANCE_ID = 2**63 - 1
_BYTE_ORDER_MARK = b"\xef\xbb\xbf"
_NEWLINE = b"\n"
_CHUNK = 1 << 20  # how much of the file is read at a time where it is not read statement by statement
_NARROW = 0xFFFFFFFF  # the largest place in a file that array("I") holds

_STATEMENT = re.compile(
    rb"""(?:\s++|/\*.*?\*/)*+                 # layout and comments between statements
         (?:\#(\d++)\s*+=\s*+)?               # the id of an instance
         ((?:[^;'"/]++|'[^']*+'|"[^"]*+"|/\*.*?\*/)*+)  # the rest; a semicolon in a string does not end it
         ;""",
    re.VERBOSE | re.DOTALL,
)
_TOKEN = re.compile(
    rb"""'[^']*+(?:''[^']*+)*+'               # a string, in which '' is one quote
       | "[^"]*+"                             # binary
       | \#\d++                               # a reference
       | [+-]?\d++(?:\.\d*+)?(?:[eE][+-]?\d++)?   # a number
       | \.[A-Za-z0-9_]++\.                   # an enumeration or a logical
       | !?[A-Za-z_][A-Za-z0-9_]*+            # a keyword
       | /\*.*?\*/                            # a comment
       | \S                                   # punctuation, or something that is not allowed here
    """,
    re.VERBOSE | re.DOTALL,
)
_ESCAPE = re.compile(
    rb"""\\\\                                 # one backslash
       | \\P([A-I])\\                         # the code page for what follows
       | \\S\\(.)                             # one character from the code page's upper half
       | \\X\\([0-9A-F]{2})                   # one character of ISO 8859-1
       | \\X2\\((?:[0-9A-F]{4})*+)\\X0\\      # UTF-16
       | \\X4\\((?:[0-9A-F]{8})*+)\\X0\\      # UTF-32
    """,
    re.VERBOSE | re.DOTALL,
)
_HASH, _OPEN, _QUOTE, _BINARY, _DOT = 0x23, 0x28, 0x27, 0x22, 0x2E
_NUMBER_START = frozenset(b"+-0123456789")
_KEYWORD_START = frozenset(b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz_!")
_ALONE = frozenset((b"$", b"*"))
_KEYWORD = re.compile(rb"\s*+(!?[A-Za-z_][A-Za-z0-9_]*+)")
_ASCII = bytes(range(0x80))
_NEEDS_ESCAPE = re.compile(r"[^\x20-\x7e]+|['\\]")
_LAST_BMP = 0xFFFF


class StepError(ValueError):
    """The file is not an exchange structure this reader can stand behind."""


def _decoded(inner: bytes) -> str:
    """The characters of a string that holds escapes. A backslash that starts no escape stands for itself."""
    parts: list[str] = []
    position = 0
    page = "iso-8859-1"
    for match in _ESCAPE.finditer(inner):
        parts.append(inner[position : match.start()].decode("ascii"))
        position = match.end()
        code_page, upper, single, wide, wider = match.groups()
        if code_page is not None:
            page = f"iso-8859-{code_page[0] - 0x40}"
        elif upper is not None:
            parts.append(bytes((upper[0] + 0x80,)).decode(page, "replace"))
        elif single is not None:
            parts.append(chr(int(single, 16)))
        elif wide is not None:
            parts.append(bytes.fromhex(wide.decode("ascii")).decode("utf-16-be", "surrogatepass"))
        elif wider is not None:
            try:
                parts.append(bytes.fromhex(wider.decode("ascii")).decode("utf-32-be", "surrogatepass"))
            except UnicodeDecodeError as exc:
                raise StepError("a \\X4\\ escape names no character") from exc
        else:
            parts.append("\\")
    parts.append(inner[position:].decode("ascii"))
    return "".join(parts)


def _string(token: bytes) -> bytes:
    inner = token[1:-1]
    if b"''" in inner:
        inner = inner.replace(b"''", b"'")
    if not inner.isascii():
        # Not valid STEP. Which encoding the bytes were meant in is a guess, so they stand as they are, and they
        # cannot come to equal a string that says the same in escapes.
        return b"x%d:%s" % (len(inner), inner)
    if b"\\" in inner:
        return string_atom(_decoded(inner))
    return b"s%d:%s" % (len(inner), inner)


def string_atom(text: str) -> bytes:
    """The canonical form of a string."""
    encoded = text.encode("utf-8", "surrogatepass")
    return b"s%d:%s" % (len(encoded), encoded)


def string_of_atom(atom: bytes) -> str:
    return atom.split(b":", 1)[1].decode("utf-8", "surrogatepass")


def _number(token: bytes) -> bytes:
    try:
        if b"." in token or b"e" in token or b"E" in token:
            return b"r%s" % float(token).hex().encode("ascii")
        return b"i%d" % int(token)
    except ValueError as exc:  # more digits than Python reads
        raise StepError("a number cannot be read") from exc


def _instance_id(digits: bytes) -> int:
    """An id, which has to fit where the databases keep it. The zeros in front of one carry no meaning."""
    try:
        step_id = int(digits)
    except ValueError as exc:  # more digits than Python reads
        raise StepError("an instance id cannot be read") from exc
    if step_id > MAX_INSTANCE_ID:
        raise StepError(f"the instance id {digits[:40]!r} is too large")
    return step_id


def _parameters(tokens: list[bytes], index: int, depth: int) -> tuple[list[Any], int]:
    """The values up to the closing parenthesis, which is at or after ``index``, and the place after it."""
    if depth > MAX_NESTING:
        raise StepError(f"parameters are nested deeper than {MAX_NESTING} levels")
    items: list[Any] = []
    if tokens[index] == b")":
        return items, index + 1
    while True:
        token = tokens[index]
        index += 1
        first = token[0]
        if first in _NUMBER_START:
            items.append(_number(token))
        elif first == _HASH:
            items.append(_instance_id(token[1:]))
        elif first == _QUOTE:
            items.append(_string(token))
        elif first == _OPEN:
            nested, index = _parameters(tokens, index, depth + 1)
            items.append(nested)
        elif token in _ALONE or first == _BINARY or (first == _DOT and len(token) > 1):
            items.append(token)
        elif first in _KEYWORD_START:
            if tokens[index] != b"(":
                raise StepError(f"{token!r} is not followed by parameters")
            nested, index = _parameters(tokens, index + 1, depth + 1)
            items.append((token.upper(), nested))
        else:
            raise StepError(f"{token!r} cannot stand where a value should")
        token = tokens[index]
        index += 1
        if token == b",":
            continue
        if token == b")":
            return items, index
        raise StepError(f"{token!r} cannot follow a value")


def _keyword_and_parameters(tokens: list[bytes], index: int) -> tuple[bytes, list[Any], int]:
    keyword = tokens[index]
    if keyword[0] not in _KEYWORD_START:
        raise StepError(f"{keyword!r} is not a keyword")
    if tokens[index + 1] != b"(":
        raise StepError(f"{keyword!r} is not followed by parameters")
    parameters, index = _parameters(tokens, index + 2, 1)
    return keyword.upper(), parameters, index


def parse_statement(body: bytes) -> tuple[bytes, list[Any]]:
    """The keyword and the parameters of one statement, with its id and its semicolon taken off.

    A complex instance, ``(IFCA(1)IFCB(2))``, has the keywords together as its keyword and a typed value per part
    as its parameters. No IFC schema has one, so it matches nothing but its own spelling.
    """
    tokens = _TOKEN.findall(body)
    if b"/*" in body:
        tokens = [token for token in tokens if not token.startswith(b"/*")]
    try:
        if tokens[0] != b"(":
            keyword, parameters, index = _keyword_and_parameters(tokens, 0)
        else:
            parameters = []
            names: list[bytes] = []
            index = 1
            while tokens[index] != b")":
                name, nested, index = _keyword_and_parameters(tokens, index)
                names.append(name)
                parameters.append((name, nested))
            index += 1
            keyword = b"(%s)" % b" ".join(names)
    except IndexError as exc:
        raise StepError("a statement ends too early") from exc
    if index != len(tokens):
        raise StepError("a statement goes on after its parameters")
    return keyword, parameters


def exact_text(value: Any) -> bytes:
    """A value with references and order as they stand. Two values with the same text are the same value."""
    if isinstance(value, bytes):
        return value
    if isinstance(value, int):
        return b"#%d" % value
    if isinstance(value, list):
        return b"(%s)" % b",".join([exact_text(item) for item in value])
    return b"%s(%s)" % (value[0], b",".join([exact_text(item) for item in value[1]]))


def _real_text(value: float) -> bytes:
    if value in (float("inf"), float("-inf")):  # what a REAL beyond a double's range was read as, and reads as again
        return b"1.E+999" if value > 0 else b"-1.E+999"
    mantissa, _e, exponent = repr(value).partition("e")
    if "." not in mantissa:
        mantissa += "."
    elif mantissa.endswith(".0"):
        mantissa = mantissa[:-1]
    return f"{mantissa}E{exponent}".encode("ascii") if exponent else mantissa.encode("ascii")


def _escaped(match: re.Match[str]) -> str:
    found = match.group(0)
    if found == "'":
        return "''"
    if found == "\\":
        return "\\\\"
    if max(found) <= chr(_LAST_BMP):
        return f"\\X2\\{found.encode('utf-16-be', 'surrogatepass').hex().upper()}\\X0\\"
    return f"\\X4\\{found.encode('utf-32-be', 'surrogatepass').hex().upper()}\\X0\\"


def value_text(value: Any) -> bytes:
    """A value as an exchange file writes it."""
    if isinstance(value, int):
        return b"#%d" % value
    if isinstance(value, list):
        return b"(%s)" % b",".join([value_text(item) for item in value])
    if isinstance(value, tuple):
        return b"%s(%s)" % (value[0], b",".join([value_text(item) for item in value[1]]))
    first = value[:1]
    if first == b"r":
        return _real_text(float.fromhex(value[1:].decode("ascii")))
    if first == b"i":
        return value[1:]
    if first == b"s":
        return b"'%s'" % _NEEDS_ESCAPE.sub(_escaped, string_of_atom(value)).encode("ascii")
    if first == b"x":
        return b"'%s'" % value.split(b":", 1)[1].replace(b"'", b"''")
    return value


def statement_text(keyword: bytes, parameters: list[Any]) -> bytes:
    """A keyword and its parameters as a file writes them; a complex instance has no commas between its parts."""
    if keyword[:1] == b"(":
        return b"(%s)" % b"".join([value_text(part) for part in parameters])
    return b"%s(%s)" % (keyword, b",".join([value_text(item) for item in parameters]))


def write_exchange(out: BinaryIO, header: Iterable[tuple[bytes, list[Any]]], instances: Iterable[bytes]) -> None:
    """Write a whole file. ``instances`` are finished lines, ``#id=...;``, in the order they should have."""
    out.write(b"ISO-10303-21;\nHEADER;\n")
    for keyword, parameters in header:
        out.write(b"%s;\n" % statement_text(keyword, parameters))
    out.write(b"ENDSEC;\nDATA;\n")
    for line in instances:
        out.write(line)
    out.write(b"ENDSEC;\nEND-ISO-10303-21;\n")


def statements_of(text: bytes) -> Iterator[tuple[int, bytes]]:
    """The instances in a run of ``#id=...;`` lines, with what ends each: a raw string can hold a line break."""
    position = 0
    while position < len(text):
        match = _STATEMENT.match(text, position)
        if match is None or match.group(1) is None:
            raise StepError("a block of instances holds something else")
        yield int(match.group(1)), text[position : match.end()].lstrip()
        position = match.end()
        if text[position : position + 1] == _NEWLINE:
            position += 1


def _schema_name(parameters: list[Any]) -> str:
    names = parameters[0] if parameters else None
    if isinstance(names, list) and len(names) == 1 and isinstance(names[0], bytes) and names[0][:1] == b"s":
        return names[0].split(b":", 1)[1].decode("utf-8", "surrogatepass")
    raise StepError("FILE_SCHEMA does not name one schema")


class StepFile:
    """One exchange structure. Statements are parsed when they are asked for; only the file's bytes are kept, which may
    be a memory map of the file, and where each instance stands in them, in compact tables.

    A place is where an instance stands among the instances of the file, counted from 0.
    """

    def __init__(self, data: bytes | mmap.mmap) -> None:
        self.data = data
        self.header: dict[bytes, bytes] = {}
        self.header_values: list[tuple[bytes, list[Any]]] = []
        self.schema = ""
        wide = "I" if len(data) <= _NARROW else "q"
        self._ids = array("q")
        self._starts = array(wide)
        self._ends = array(wide)
        self._sorted = self._ids  # the ids in ascending order, to look one up in
        self._order: array[int] | None = None  # the place of each of those, unless the file has its ids in order
        self._keywords: tuple[list[bytes], array[int]] | None = None
        self._scan()

    def _line(self, position: int) -> int:
        data = self.data
        return 1 + sum(data[at : min(at + _CHUNK, position)].count(_NEWLINE) for at in range(0, position, _CHUNK))

    def _statement(self, position: int) -> re.Match[bytes]:
        match = _STATEMENT.match(self.data, position)
        if match is None:
            raise StepError(f"line {self._line(position)} starts no statement")
        return match

    def _word(self, position: int, word: bytes) -> int:
        match = self._statement(position)
        found = match.group(2).strip()
        if found != word:
            raise StepError(f"{word.decode('ascii')} is what should come here, not {found[:40]!r}")
        return match.end()

    def _scan(self) -> None:
        position = len(_BYTE_ORDER_MARK) if self.data[: len(_BYTE_ORDER_MARK)] == _BYTE_ORDER_MARK else 0
        position = self._word(position, b"ISO-10303-21")
        position = self._word(position, b"HEADER")
        while True:
            match = self._statement(position)
            position = match.end()
            body = match.group(2)
            if body.strip() == b"ENDSEC":
                break
            keyword, parameters = parse_statement(body)
            self.header[keyword] = b",".join([exact_text(item) for item in parameters])
            self.header_values.append((keyword, parameters))
            if keyword == b"FILE_SCHEMA":
                self.schema = _schema_name(parameters)
        position = self._word(position, b"DATA")
        ids, starts, ends = self._ids, self._starts, self._ends
        last = -1
        ascending = True
        while True:
            match = self._statement(position)
            position = match.end()
            number = match.group(1)
            if number is None:
                if match.group(2).strip() != b"ENDSEC":
                    raise StepError(f"line {self._line(match.start())} is not an instance")
                break
            step_id = _instance_id(number)
            if step_id > last:
                last = step_id
            elif ascending:
                if step_id == last:
                    raise StepError(f"instance #{step_id} is defined twice")
                ascending = False  # an id that stands twice is found when they are sorted
            ids.append(step_id)
            start, end = match.span(2)
            starts.append(start)
            ends.append(end)
        self._word(position, b"END-ISO-10303-21")
        if not ascending:
            self._sort()

    def _sort(self) -> None:
        """Sort the ids to look them up in, and refuse the first one in the file that stands there twice."""
        ids = self._ids
        shift = len(ids).bit_length()
        keys = sorted((step_id << shift) | place for place, step_id in enumerate(ids))  # by id, then by place
        self._sorted = array("q", (key >> shift for key in keys))
        self._order = array("q", (key & ((1 << shift) - 1) for key in keys))
        del keys
        pairs = zip(islice(self._order, 1, None), pairwise(self._sorted), strict=True)
        twice = [place for place, (one, other) in pairs if one == other]
        if twice:
            raise StepError(f"instance #{ids[min(twice)]} is defined twice")

    def __len__(self) -> int:
        return len(self._ids)

    def __contains__(self, step_id: object) -> bool:
        return self.place(step_id) >= 0

    def __getitem__(self, step_id: int) -> tuple[bytes, list[Any]]:
        _step_id, keyword, parameters = self.at(self._place_of(step_id))
        return keyword, parameters

    def __iter__(self) -> Iterator[tuple[int, bytes, list[Any]]]:
        for place in range(len(self._ids)):
            yield self.at(place)

    def ids(self) -> list[int]:
        return self._ids.tolist()

    def place(self, step_id: object) -> int:
        """Where the instance with this id stands, or -1 if the file has none."""
        if not isinstance(step_id, int):
            return -1
        ids = self._sorted
        index = bisect_left(ids, step_id)
        if index == len(ids) or ids[index] != step_id:
            return -1
        return index if self._order is None else self._order[index]

    def _place_of(self, step_id: int) -> int:
        place = self.place(step_id)
        if place < 0:
            raise KeyError(step_id)
        return place

    def at(self, place: int) -> tuple[int, bytes, list[Any]]:
        """The id, the keyword and the parameters of the instance at a place."""
        keyword, parameters = parse_statement(self.data[self._starts[place] : self._ends[place]])
        return self._ids[place], keyword, parameters

    def places_by_id(self) -> Iterable[int]:
        """The places of the instances, in order of id."""
        return range(len(self._ids)) if self._order is None else self._order

    def _keyword_at(self, place: int) -> bytes:
        match = _KEYWORD.match(self.data, self._starts[place], self._ends[place])
        return match.group(1).upper() if match else self.at(place)[1]

    def keyword_of(self, step_id: int) -> bytes:
        """An instance's keyword, without parsing it where that can be helped."""
        return self._keyword_at(self._place_of(step_id))

    def keywords(self) -> tuple[list[bytes], array[int]]:
        """The keywords of the file once each, and for each place the index of its instance's keyword among them."""
        if self._keywords is None:
            names: list[bytes] = []
            index: dict[bytes, int] = {}
            codes = array("I")
            for place in range(len(self._ids)):
                keyword = self._keyword_at(place)
                code = index.get(keyword)
                if code is None:
                    code = index[keyword] = len(names)
                    names.append(keyword)
                codes.append(code)
            self._keywords = names, codes
        return self._keywords

    def ids_of(self, keyword: bytes) -> list[int]:
        """The ids of the instances with this keyword, in the order of the file."""
        names, codes = self.keywords()
        if keyword not in names:
            return []
        code, ids = names.index(keyword), self._ids
        return [ids[place] for place, found in enumerate(codes) if found == code]

    def text_of(self, step_id: int, limit: int = 200) -> str:
        """How the instance is written, for a report."""
        place = self._place_of(step_id)
        start, end = self._starts[place], self._ends[place]
        text = self.data[start : min(end, start + limit)].decode("ascii", "replace")
        return f"#{step_id}={text}…" if end - start > limit else f"#{step_id}={text}"

    def raw_bytes(self) -> int:
        """How many bytes above 0x7F the file holds. None of them belongs in an exchange structure."""
        data = self.data
        return sum(len(data[at : at + _CHUNK].translate(None, _ASCII)) for at in range(0, len(data), _CHUNK))
