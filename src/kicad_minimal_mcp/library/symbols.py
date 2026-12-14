"""Building a symbol entry for a ``.kicad_sym`` library file.

The entry is the shape KiCad's symbol editor writes for a new symbol: the
mandatory fields and attributes, plus the ``ki_keywords`` and ``ki_fp_filters``
properties. Pins and graphics are added afterwards through the IPC API, so this
module never touches a symbol that already exists.

The field and attribute names follow ``kiapi.schematic.types.SchematicField``
and ``SchematicSymbol`` so the payload can move to the IPC command when KiCad
gains one.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

from kicad_minimal_mcp.library import sexpr
from kicad_minimal_mcp.parsing import boolean, mapping, number, optional, text
from kicad_minimal_mcp.units import PointMm

MANDATORY_FIELDS = ("Reference", "Value", "Footprint", "Datasheet", "Description")

DEFAULT_FIELD_POSITIONS: dict[str, tuple[float, float]] = {
    "Reference": (0.0, 5.08),
    "Value": (0.0, -5.08),
    "Footprint": (0.0, -7.62),
    "Datasheet": (0.0, -10.16),
    "Description": (0.0, -12.7),
}

DEFAULT_FONT_MM = 1.27
KICAD_PIN_NAME_OFFSET_MM = 0.508
DEFAULT_PIN_NAME_OFFSET_MM = 1.016
"""The house symbols put pin names inside the body, 0.508 mm further in."""


def _indent(level: int) -> str:
    return sexpr.TAB * level


def _yes_no(value: bool) -> str:
    return "yes" if value else "no"


@dataclass(frozen=True)
class SymbolField:
    """One ``(property ...)`` block of a symbol entry."""

    name: str
    text: str
    at: PointMm = field(default_factory=lambda: PointMm(0.0, 0.0))
    angle: float = 0.0
    visible: bool = True
    show_name: bool = False
    allow_auto_place: bool = True

    @classmethod
    def parse(cls, data: object, name: str = "field") -> SymbolField:
        values = mapping(data, name)
        position = optional(values, "at", PointMm.parse, name) or PointMm(0.0, 0.0)

        return cls(
            name=text(values.get("name"), f"{name}.name"),
            text=text(values.get("text") or "", f"{name}.text"),
            at=position,
            angle=optional(values, "angle", number, name) or 0.0,
            visible=optional(values, "visible", boolean, name) is not False,
            show_name=optional(values, "show_name", boolean, name) is True,
            allow_auto_place=optional(values, "allow_auto_place", boolean, name)
            is not False,
        )

    def to_sexpr(self, level: int) -> str:
        indent = _indent(level)
        lines = [
            f"{indent}(property {sexpr.quote(self.name)} {sexpr.quote(self.text)}",
            (
                f"{indent}{sexpr.TAB}(at {sexpr.number(self.at.x_mm)} "
                f"{sexpr.number(self.at.y_mm)} {sexpr.number(self.angle)})"
            ),
            f"{indent}{sexpr.TAB}(show_name {_yes_no(self.show_name)})",
            f"{indent}{sexpr.TAB}(do_not_autoplace {_yes_no(not self.allow_auto_place)})",
        ]

        if not self.visible:
            lines.append(f"{indent}{sexpr.TAB}(hide yes)")

        lines.extend(
            [
                f"{indent}{sexpr.TAB}(effects",
                f"{indent}{sexpr.TAB * 2}(font",
                (
                    f"{indent}{sexpr.TAB * 3}(size {sexpr.number(DEFAULT_FONT_MM)} "
                    f"{sexpr.number(DEFAULT_FONT_MM)})"
                ),
                f"{indent}{sexpr.TAB * 2})",
                f"{indent}{sexpr.TAB})",
                f"{indent})",
            ]
        )

        return "\n".join(lines)


@dataclass(frozen=True)
class SymbolSpec:
    """A complete new symbol, without pins or graphics."""

    name: str
    fields: Sequence[SymbolField]
    exclude_from_sim: bool = False
    in_bom: bool = True
    on_board: bool = True
    in_pos_files: bool = True
    duplicate_pin_numbers_are_jumpers: bool = False
    pin_name_offset_mm: float | None = DEFAULT_PIN_NAME_OFFSET_MM
    show_pin_names: bool = True
    show_pin_numbers: bool = True

    def to_sexpr(self, level: int = 1) -> str:
        indent = _indent(level)
        lines = [f"{indent}(symbol {sexpr.quote(self.name)}"]

        if self.pin_name_offset_mm is not None or not self.show_pin_names:
            lines.append(f"{indent}{sexpr.TAB}(pin_names")
            offset = self.pin_name_offset_mm

            if offset is not None and offset != KICAD_PIN_NAME_OFFSET_MM:
                lines.append(f"{indent}{sexpr.TAB * 2}(offset {sexpr.number(offset)})")

            if not self.show_pin_names:
                lines.append(f"{indent}{sexpr.TAB * 2}(hide yes)")

            lines.append(f"{indent}{sexpr.TAB})")

        if not self.show_pin_numbers:
            lines.append(f"{indent}{sexpr.TAB}(pin_numbers (hide yes))")

        lines.extend(
            [
                f"{indent}{sexpr.TAB}(exclude_from_sim {_yes_no(self.exclude_from_sim)})",
                f"{indent}{sexpr.TAB}(in_bom {_yes_no(self.in_bom)})",
                f"{indent}{sexpr.TAB}(on_board {_yes_no(self.on_board)})",
                f"{indent}{sexpr.TAB}(in_pos_files {_yes_no(self.in_pos_files)})",
                (
                    f"{indent}{sexpr.TAB}(duplicate_pin_numbers_are_jumpers "
                    f"{_yes_no(self.duplicate_pin_numbers_are_jumpers)})"
                ),
            ]
        )

        lines.extend(field.to_sexpr(level + 1) for field in self.fields)
        lines.append(f"{indent}{sexpr.TAB}(embedded_fonts no)")
        lines.append(f"{indent})")

        return "\n".join(lines)


def check_name(name: str) -> str:
    """Reject a symbol name that a library cannot hold."""
    if not name or ":" in name or "\n" in name or "\r" in name:
        raise ValueError(
            "a symbol name must be non-empty and must not contain ':' or a newline"
        )

    return name


def existing_symbols(text: str) -> dict[str, sexpr.Span]:
    """Return the top-level symbol entries, keyed by name."""
    entries: dict[str, sexpr.Span] = {}
    root = sexpr.root(text)

    for child in sexpr.child_lists(text, root):
        if sexpr.head(text, child.span) != "symbol":
            continue

        names = sexpr.string_values(text, child.span)

        if names:
            entries[names[0]] = child.span

    return entries


def add_symbol(text: str, spec: SymbolSpec) -> str:
    """Return ``text`` with ``spec`` appended as the last entry."""
    check_name(spec.name)

    if spec.name in existing_symbols(text):
        raise ValueError(
            f"symbol {spec.name!r} already exists in the library; delete it in the "
            "symbol editor or use another name"
        )

    return sexpr.append_child(text, sexpr.root(text), spec.to_sexpr(), "")
