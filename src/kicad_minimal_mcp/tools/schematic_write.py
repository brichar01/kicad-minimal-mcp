"""Schematic item write, document, and symbol placement tools."""

from __future__ import annotations

from typing import Any

from kipy import KiCad
from kipy.proto.schematic.schematic_types_pb2 import SchematicSymbolOrientation
from kipy.schematic import Schematic

from kicad_minimal_mcp.app import mcp
from kicad_minimal_mcp.documents import document_to_dict, find_schematic_document
from kicad_minimal_mcp.enums import enum_converter
from kicad_minimal_mcp.results import Status, ToolResult
from kicad_minimal_mcp.schematic.editor import (
    delete_items_by_id,
    schematic_editor,
    write_item_specs,
)
from kicad_minimal_mcp.schematic.items import (
    item_to_payload,
    parse_item_spec,
)
from kicad_minimal_mcp.tools.runner import (
    ToolError,
    open_document,
    requested_library_id,
    run_tool,
)
from kicad_minimal_mcp.type_filters import summary_payload
from kicad_minimal_mcp.units import PointMm


def _open_schematic(kicad: KiCad, result: ToolResult) -> Schematic:
    """Resolve the open schematic and record its metadata on the result."""
    document = open_document(
        kicad,
        find_schematic_document,
        None,
        noun="schematic",
        unavailable_status=Status.SCHEMATIC_UNAVAILABLE,
    )
    result.connected = True
    result.body["document"] = document_to_dict(document)

    return schematic_editor(kicad, document)


@mcp.tool()
def write_schematic_items(
    items: list[dict[str, Any]],
    save: bool = False,
    commit_message: str = "",
    dry_run: bool = False,
) -> dict[str, Any]:
    """Write items into the open schematic using an atomic IPC commit.

    ``items`` uses the same shape as the ``items`` returned by
    :func:`get_schematic_items`, restricted to the writable subset. A spec with
    an ``id`` updates that item; a spec without one creates a new item. Every
    field is optional when updating, and the mandatory fields for a new item
    depend on its type:

    - ``text``: ``value`` and ``position`` (optional ``size``)
    - ``text_box``: ``value``, ``top_left``, ``bottom_right``
    - ``line``: ``start`` and ``end`` (optional ``line_type``; defaults to a
      wire, also accepts ``bus`` and ``graphic``)
    - ``junction``: ``position`` (optional ``diameter_mm``)
    - ``no_connect``: ``position`` (optional ``size_mm``)
    - ``bus_entry``: ``position`` and ``offset`` (optional ``entry_type``)
    - ``label``, ``global_label``, ``hierarchical_label``, ``directive_label``:
      ``text`` and ``position``, plus optional ``spin_style`` and ``shape``

    Positions are millimetres. Symbols, sheets, graphics, rule areas, tables,
    bitmaps, and groups are readable but not writable through this tool yet, so
    a spec naming one is refused with an ``invalid_request`` result instead of
    being applied silently.

    The edit is one commit: updates are applied first, then creates. ``save``
    persists the schematic to disk and defaults to false, so an unsaved edit can
    be reviewed in the editor first. ``commit_message`` becomes the undo-history
    message. ``dry_run`` applies the same requests but drops the commit, which
    previews the change without adding an undo step or touching the document;
    ``created_items`` then lists the items KiCad would have created.
    """
    result = ToolResult(
        body={
            "document": None,
            "applied": False,
            "committed": False,
            "saved": False,
            "dry_run": dry_run,
            "updated_count": 0,
            "created_count": 0,
            "created_items": [],
            "final_count": 0,
            "final_summary": {},
        }
    )

    def write(kicad: KiCad) -> None:
        if not items:
            raise ToolError(
                "items must contain at least one item specification",
                status=Status.INVALID_REQUEST,
            )

        specs = [parse_item_spec(item) for item in items]
        schematic = _open_schematic(kicad, result)
        summary = write_item_specs(
            schematic,
            specs,
            save=save,
            commit_message=commit_message,
            dry_run=dry_run,
        )

        result.body.update(
            {
                "applied": not dry_run,
                "committed": not dry_run,
                "saved": summary.saved,
                "updated_count": summary.updated_count,
                "created_count": summary.created_count,
                "created_items": summary.created_items or [],
                "final_count": summary.final_count,
                "final_summary": summary_payload(summary.final_summary),
            }
        )

    return run_tool(result, write)


@mcp.tool()
def delete_schematic_items(
    item_ids: list[str],
    save: bool = False,
) -> dict[str, Any]:
    """Delete schematic items by UUID using an atomic IPC commit.

    ``item_ids`` are the ``id`` values returned by :func:`get_schematic_items`.
    Every requested ID is reported in ``deleted_items`` with the status KiCad
    returned and whether the item is actually gone from the schematic
    afterwards. ``save`` persists the schematic to disk and defaults to false.
    """
    result = ToolResult(
        body={
            "document": None,
            "applied": False,
            "committed": False,
            "saved": False,
            "item_ids": item_ids,
            "removed_count": 0,
            "not_removed_count": 0,
            "deleted_items": [],
            "final_count": 0,
            "final_summary": {},
        }
    )

    def delete(kicad: KiCad) -> None:
        if not item_ids:
            raise ToolError("item_ids must not be empty", status=Status.INVALID_REQUEST)

        schematic = _open_schematic(kicad, result)
        result.body.update(
            delete_items_by_id(schematic, item_ids, save=save).to_payload()
        )

    return run_tool(result, delete)


@mcp.tool()
def save_schematic() -> dict[str, Any]:
    """Save the open schematic document to disk."""
    result = ToolResult(body={"document": None, "saved": False, "reverted": False})

    def save(kicad: KiCad) -> None:
        _open_schematic(kicad, result).save()
        result.body["saved"] = True

    return run_tool(result, save)


@mcp.tool()
def revert_schematic() -> dict[str, Any]:
    """Discard unsaved changes by reloading the schematic from disk."""
    result = ToolResult(body={"document": None, "saved": False, "reverted": False})

    def revert(kicad: KiCad) -> None:
        _open_schematic(kicad, result).revert()
        result.body["reverted"] = True

    return run_tool(result, revert)


@mcp.tool()
def place_schematic_symbol(
    lib_id: str,
    position: dict[str, Any],
    orientation: str | int | None = None,
    unit: int | None = None,
    reference: str | None = None,
    save: bool = False,
) -> dict[str, Any]:
    """Place a symbol from a loaded library onto the open schematic.

    ``lib_id`` is ``Library:Name``. Libraries must already be loaded, which is
    not the case in headless mode until the libraries are loaded explicitly.
    ``position`` is millimetres. ``orientation`` accepts an enum name such as
    ``SSO_0``; when omitted KiCad uses ``SSO_0``. ``unit`` selects a unit of a
    multi-unit symbol and defaults to the first. ``reference`` optionally assigns
    a reference designator, which KiCad validates; without it the symbol follows
    the user's auto-annotation preference. ``save`` persists the schematic to
    disk and defaults to false.
    """
    result = ToolResult(body={"document": None, "symbol": None, "saved": False})

    def place(kicad: KiCad) -> None:
        library_id = requested_library_id(lib_id)
        if library_id is None:
            raise ToolError("lib_id is required", status=Status.INVALID_REQUEST)

        if unit is not None and unit < 1:
            raise ToolError(
                "unit must be a positive integer", status=Status.INVALID_REQUEST
            )

        where = PointMm.parse(position, "position")
        symbol_orientation = (
            None
            if orientation is None
            else enum_converter(SchematicSymbolOrientation)(orientation, "orientation")
        )

        schematic = _open_schematic(kicad, result)
        placed = schematic.place_symbol_from_library(
            str(library_id),
            where.to_vector(),
            orientation=symbol_orientation,
            unit=unit,
            reference=reference,
        )

        if save:
            schematic.save()
            result.body["saved"] = True

        result.body["symbol"] = item_to_payload(placed)

    return run_tool(result, place)
