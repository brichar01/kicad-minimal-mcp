"""Schematic item and hierarchy read tools."""

from __future__ import annotations

from collections import Counter
from typing import Any

from kipy import KiCad

from kicad_minimal_mcp.app import mcp
from kicad_minimal_mcp.documents import document_to_dict, find_schematic_document
from kicad_minimal_mcp.results import Status, ToolResult
from kicad_minimal_mcp.schematic.editor import (
    hierarchy_payload,
    items_by_id,
    read_items,
    schematic_editor,
)
from kicad_minimal_mcp.schematic.items import (
    item_record,
    normalise_item_type,
    object_types,
)
from kicad_minimal_mcp.tools.runner import ToolError, open_document, run_tool
from kicad_minimal_mcp.type_filters import ALL_TYPES, summary_payload


@mcp.tool()
def get_schematic_items(
    item_type: str = "all",
    item_ids: list[str] | None = None,
) -> dict[str, Any]:
    """Read the items of the open schematic, across every sheet.

    ``item_type`` accepts ``all`` (the default), ``line``, ``junction``,
    ``no_connect``, ``bus_entry``, ``text``, ``label``, ``symbol``, ``sheet``,
    ``graphic``, ``rule_area``, ``table``, ``image``, or ``group``. ``text``
    covers both text items and text boxes, and ``label`` covers local, global,
    hierarchical, and directive labels.

    ``item_ids`` optionally restricts the read to specific item UUIDs; it takes
    precedence over ``item_type``. UUIDs that the schematic does not contain are
    reported in ``missing_item_ids``.

    The sheet the schematic editor currently displays does not scope the query:
    every sheet in the project is read. Positions and sizes are returned in
    millimetres.
    """
    result = ToolResult(
        body={
            "document": None,
            "item_type": item_type,
            "item_ids": item_ids,
            "unit": "mm",
            "count": 0,
            "summary": {},
            "missing_item_ids": [],
            "items": [],
        }
    )

    def read(kicad: KiCad) -> None:
        requested_type = normalise_item_type(item_type)
        result.body["item_type"] = (
            ALL_TYPES if requested_type is None else str(requested_type)
        )

        if item_ids is not None and not item_ids:
            raise ToolError("item_ids must not be empty", status=Status.INVALID_REQUEST)

        document = open_document(
            kicad,
            find_schematic_document,
            None,
            noun="schematic",
            unavailable_status=Status.SCHEMATIC_UNAVAILABLE,
        )
        result.connected = True
        result.body["document"] = document_to_dict(document)

        schematic = schematic_editor(kicad, document)

        if item_ids is not None:
            found = items_by_id(schematic, item_ids)
            items = list(found.values())
            result.body["missing_item_ids"] = [
                item_id for item_id in item_ids if item_id not in found
            ]
        else:
            items = read_items(schematic, object_types(requested_type))

        records = [item_record(item) for item in items]
        result.body["items"] = [record.payload for record in records]
        result.body["count"] = len(records)
        result.body["summary"] = summary_payload(
            Counter(record.category for record in records)
        )

    return run_tool(result, read)


@mcp.tool()
def get_schematic_hierarchy() -> dict[str, Any]:
    """Read the sheet hierarchy of the open schematic.

    ``root`` is the top-level sheet and ``sheets`` lists the top-level sheets with
    their nested ``children``, so ``sheets[0]`` and ``root`` normally describe the
    same sheet. Each sheet carries its name, filename, page number, KIID path, and
    human-readable path; ``all_sheets`` flattens them depth-first, and
    ``sheet_count`` counts every sheet in the project.
    """
    result = ToolResult(
        body={
            "document": None,
            "root": None,
            "sheet_count": 0,
            "sheets": [],
            "all_sheets": [],
        }
    )

    def read(kicad: KiCad) -> None:
        document = open_document(
            kicad,
            find_schematic_document,
            None,
            noun="schematic",
            unavailable_status=Status.SCHEMATIC_UNAVAILABLE,
        )
        result.connected = True
        result.body["document"] = document_to_dict(document)

        result.body.update(hierarchy_payload(schematic_editor(kicad, document)))

    return run_tool(result, read)
