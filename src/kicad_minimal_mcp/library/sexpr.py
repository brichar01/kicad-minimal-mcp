"""S-expression scanning and editing for KiCad library files.

The writers in this package change one form in a file and leave the rest
byte-for-byte alone, so a library keeps the layout KiCad wrote. Only the
operations those writers need live here: finding a form's span, walking its
children, and inserting or removing a whole child form.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from dataclasses import dataclass

WHITESPACE = " \t\r\n"
ATOM_END = WHITESPACE + '()"'
TAB = "\t"


@dataclass(frozen=True)
class Span:
    """The half-open character range of one S-expression list, parens included."""

    start: int
    end: int


@dataclass(frozen=True)
class Token:
    """One direct child of a list: a nested list, a quoted string, or an atom."""

    kind: str
    """``list``, ``string`` or ``atom``."""

    value: str
    """Decoded text for a string, raw text for an atom, empty for a list."""

    span: Span


def skip_space(text: str, index: int) -> int:
    while index < len(text) and text[index] in WHITESPACE:
        index += 1

    return index


def string_end(text: str, index: int) -> int:
    """Return the index just past the quoted string starting at ``index``."""
    index += 1

    while index < len(text):
        character = text[index]

        if character == "\\":
            index += 2
            continue

        if character == '"':
            return index + 1

        index += 1

    raise ValueError("library file has an unterminated string")


def unquote(raw: str) -> str:
    """Decode the escaped body of a quoted KiCad string."""
    result: list[str] = []
    index = 0

    while index < len(raw):
        character = raw[index]

        if character != "\\":
            result.append(character)
            index += 1
            continue

        index += 1
        escape = raw[index] if index < len(raw) else ""
        result.append({"n": "\n", "r": "\r", "t": "\t"}.get(escape, escape))
        index += 1

    return "".join(result)


def quote(value: str) -> str:
    """Encode ``value`` as a quoted KiCad string."""
    escaped = (
        value.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\r", "\\r")
    )

    return f'"{escaped}"'


def number(value: float) -> str:
    """Format a number the way KiCad prints coordinates and attributes."""
    text = f"{value:.10g}"

    return "0" if text == "-0" else text


def span_at(text: str, index: int) -> Span:
    """Return the span of the list whose opening paren is at ``index``."""
    depth = 0
    cursor = index

    while cursor < len(text):
        character = text[cursor]

        if character == '"':
            cursor = string_end(text, cursor)
            continue

        if character == "(":
            depth += 1
        elif character == ")":
            depth -= 1

            if depth == 0:
                return Span(index, cursor + 1)

        cursor += 1

    raise ValueError("library file has unbalanced parentheses")


def root(text: str) -> Span:
    """Return the span of the single top-level list a library file holds."""
    start = skip_space(text, 0)

    if start >= len(text) or text[start] != "(":
        raise ValueError("file is not a KiCad S-expression library")

    return span_at(text, start)


def children(text: str, parent: Span) -> Iterator[Token]:
    """Yield the direct children of ``parent`` in file order."""
    cursor = parent.start + 1

    while True:
        cursor = skip_space(text, cursor)

        if cursor >= parent.end - 1:
            return

        character = text[cursor]

        if character == '"':
            end = string_end(text, cursor)
            yield Token(
                "string", unquote(text[cursor + 1 : end - 1]), Span(cursor, end)
            )
            cursor = end
        elif character == "(":
            span = span_at(text, cursor)
            yield Token("list", "", span)
            cursor = span.end
        else:
            start = cursor

            while cursor < len(text) and text[cursor] not in ATOM_END:
                cursor += 1

            yield Token("atom", text[start:cursor], Span(start, cursor))


def child_lists(text: str, parent: Span) -> list[Token]:
    """Return the list children of ``parent``."""
    return [child for child in children(text, parent) if child.kind == "list"]


def head(text: str, form: Span) -> str | None:
    """Return the leading atom of ``form``, such as ``symbol`` or ``model``."""
    for child in children(text, form):
        return child.value if child.kind == "atom" else None

    return None


def string_values(text: str, form: Span) -> list[str]:
    """Return the quoted strings directly inside ``form``."""
    return [child.value for child in children(text, form) if child.kind == "string"]


def find_list(text: str, parent: Span, name: str) -> Span | None:
    """Return the first direct child list whose head atom is ``name``."""
    for child in child_lists(text, parent):
        if head(text, child.span) == name:
            return child.span

    return None


def vector(text: str, parent: Span, name: str) -> tuple[float, float, float] | None:
    """Read an ``(name (xyz x y z))`` child as a tuple."""
    form = find_list(text, parent, name)

    if form is None:
        return None

    xyz = find_list(text, form, "xyz")

    if xyz is None:
        return None

    values = [child.value for child in children(text, xyz) if child.kind == "atom"][1:]

    if len(values) != 3:
        return None

    return (float(values[0]), float(values[1]), float(values[2]))


def append_child(text: str, parent: Span, block: str, indent: str) -> str:
    """Insert ``block`` as the last child of ``parent``, before its closing paren."""
    close = parent.end - 1
    prefix = text[:close].rstrip(" \t")

    if prefix.endswith(("\n", "\r")):
        prefix = prefix[:-1]

    return f"{prefix}\n{block.rstrip()}\n{indent}{text[close:]}"


def remove_children(text: str, parent: Span, spans: Sequence[Span]) -> str:
    """Remove list children, with the line each one sits on.

    ``spans`` must be in file order. Nothing outside the removed lines changes.
    """
    pieces: list[str] = []
    cursor = parent.start

    for span in spans:
        start = span.start

        while start > cursor and text[start - 1] in " \t":
            start -= 1

        end = span.end

        if text.startswith("\r\n", end):
            end += 2
        elif text.startswith("\n", end):
            end += 1

        pieces.append(text[cursor:start])
        cursor = end

    pieces.append(text[cursor:])

    return "".join(pieces)
