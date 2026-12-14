"""Create a symbol entry in a ``.kicad_sym`` library file."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any

from kipy import KiCad

from kicad_minimal_mcp.app import mcp
from kicad_minimal_mcp.identifiers import LibraryId
from kicad_minimal_mcp.library import symbols, tables
from kicad_minimal_mcp.library.tables import LibraryKind
from kicad_minimal_mcp.parsing import mapping
from kicad_minimal_mcp.results import ToolResult
from kicad_minimal_mcp.tools.runner import run_tool
from kicad_minimal_mcp.units import PointMm

HIDDEN_MANDATORY_FIELDS = frozenset({"Footprint", "Datasheet", "Description"})


def _override(base: symbols.SymbolField, data: object) -> symbols.SymbolField:
    """Apply a caller's field entry to the default, keeping keys it omits."""
    values = mapping(data, "field")
    merged: dict[str, Any] = {
        "name": values.get("name", base.name),
        "text": values.get("text", base.text),
        "at": values.get("at", {"x_mm": base.at.x_mm, "y_mm": base.at.y_mm}),
        "angle": values.get("angle", base.angle),
        "visible": values.get("visible", base.visible),
        "show_name": values.get("show_name", base.show_name),
        "allow_auto_place": values.get("allow_auto_place", base.allow_auto_place),
    }

    return symbols.SymbolField.parse(merged)


def _fields(
    reference: str,
    value: str,
    footprint: str | None,
    datasheet: str | None,
    description: str | None,
    keywords: Sequence[str],
    footprint_filters: Sequence[str],
    overrides: Sequence[object],
) -> list[symbols.SymbolField]:
    texts = {
        "Reference": reference,
        "Value": value,
        "Footprint": footprint or "",
        "Datasheet": datasheet or "",
        "Description": description or "",
    }
    fields = [
        symbols.SymbolField(
            name=name,
            text=texts[name],
            at=PointMm(*symbols.DEFAULT_FIELD_POSITIONS[name]),
            visible=name not in HIDDEN_MANDATORY_FIELDS,
            allow_auto_place=name in HIDDEN_MANDATORY_FIELDS,
        )
        for name in symbols.MANDATORY_FIELDS
    ]
    by_name = {field.name: index for index, field in enumerate(fields)}

    for item in overrides:
        entry = mapping(item, "field")
        name = entry.get("name")

        if not isinstance(name, str) or not name:
            raise ValueError("each field needs a name")

        if name in by_name:
            fields[by_name[name]] = _override(fields[by_name[name]], entry)
        else:
            fields.append(symbols.SymbolField.parse(entry))
            by_name[name] = len(fields) - 1

    if keywords:
        fields.append(
            symbols.SymbolField(
                name="ki_keywords",
                text=" ".join(keywords),
                visible=False,
                allow_auto_place=False,
            )
        )

    if footprint_filters:
        filters = [item.replace(" ", "\\ ") for item in footprint_filters]
        fields.append(
            symbols.SymbolField(
                name="ki_fp_filters",
                text=" ".join(filters),
                visible=False,
                allow_auto_place=False,
            )
        )

    return fields


@mcp.tool()
def create_library_symbol(
    lib_id: str,
    value: str,
    reference: str = "U",
    footprint: str | None = None,
    datasheet: str | None = None,
    description: str | None = None,
    keywords: list[str] | None = None,
    footprint_filters: list[str] | None = None,
    fields: list[dict[str, Any]] | None = None,
    exclude_from_sim: bool = False,
    in_bom: bool = True,
    on_board: bool = True,
    in_pos_files: bool = True,
    pin_name_offset_mm: float | None = symbols.DEFAULT_PIN_NAME_OFFSET_MM,
    show_pin_names: bool = True,
    show_pin_numbers: bool = True,
) -> dict[str, Any]:
    """Create a symbol entry directly in a library file, then reload the library.

    KiCad 11's IPC API cannot create a symbol: the symbol editor refuses a
    whole-symbol create, and neither ``CreateDocument`` nor the library commands
    add a library entry. This tool writes the entry to the ``.kicad_sym`` file
    instead, in the same form the symbol editor writes for a new symbol, so the
    symbol can then be opened and built with ``write_symbol_items``.

    ``lib_id`` is ``Library:Name``. The library is found through the
    ``sym-lib-table`` files under KiCad's configuration directory
    (``KICAD_CONFIG_HOME``, or ``$XDG_CONFIG_HOME/kicad``, or
    ``~/.config/kicad``), newest version first. Only a KiCad-format library is
    supported, and the entry is refused when the name already exists.

    ``value`` is the orderable part number; ``reference`` is the reference
    designator prefix. ``footprint``, ``datasheet``, and ``description`` fill the
    matching mandatory fields, and ``keywords`` and ``footprint_filters`` become
    the hidden ``ki_keywords`` and ``ki_fp_filters`` properties. Field names and
    attributes follow ``kiapi.schematic.types.SchematicField``.

    ``fields`` overrides mandatory fields by name and appends user fields. Each
    entry accepts ``name``, ``text``, ``at`` (``x_mm``/``y_mm``), ``angle``,
    ``visible``, ``show_name``, and ``allow_auto_place``; omitted keys keep the
    default, so a caller can move a field without restating its text. Reference
    and Value default to (0, 5.08) and (0, -5.08) mm, and the hidden fields to
    (0, -7.62), (0, -10.16), and (0, -12.7) mm. Positions matter: the IPC API
    cannot move a symbol field afterwards, so set them against the body the
    symbol will have.

    The file is replaced atomically and the rest of the library is left
    byte-for-byte as it was. After the write, a running KiCad is asked to reload
    the library; ``reloaded`` reports whether that happened, and the file is
    already written either way.
    """
    result = ToolResult(
        body={
            "library": None,
            "entry": None,
            "file": None,
            "created": False,
            "reloaded": False,
            "reload_error": None,
            "symbol": None,
            "fields": [],
        }
    )

    target = LibraryId.parse(lib_id)
    spec = symbols.SymbolSpec(
        name=symbols.check_name(target.entry_name),
        fields=_fields(
            reference=reference,
            value=value,
            footprint=footprint,
            datasheet=datasheet,
            description=description,
            keywords=keywords or [],
            footprint_filters=footprint_filters or [],
            overrides=fields or [],
        ),
        exclude_from_sim=exclude_from_sim,
        in_bom=in_bom,
        on_board=on_board,
        in_pos_files=in_pos_files,
        pin_name_offset_mm=pin_name_offset_mm,
        show_pin_names=show_pin_names,
        show_pin_numbers=show_pin_numbers,
    )

    def create(kicad: KiCad) -> None:
        location = tables.resolve(
            LibraryKind.SYMBOL, target.library_nickname, target.entry_name
        )
        path = Path(location.uri)
        result.body.update(
            {
                "library": {
                    "nickname": location.nickname,
                    "table": str(location.table),
                    "file": str(path),
                },
                "entry": target.entry_name,
                "file": str(path),
                "symbol": str(target),
            }
        )

        original = path.read_text(encoding="utf-8")
        updated = symbols.add_symbol(original, spec)
        tables.write_text(path, updated)
        result.body["created"] = True
        result.body["fields"] = [field.name for field in spec.fields]

        reload = tables.reload_library(kicad, LibraryKind.SYMBOL, location.nickname)
        result.connected = reload.reached
        result.body["reloaded"] = reload.loaded
        result.body["reload_error"] = reload.error

    return run_tool(result, create)
