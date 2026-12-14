"""Integration tests for schematic reads through the MCP server."""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.integration

PROJECT_NAME = "super-proto-board"

# Recorded from the workspace nightly with the example sheet open in the
# schematic editor: 4 wires, 3 labels, 4 symbols, 1 sheet symbol, and the note
# and text box the text fixture was recorded with.
ITEMS_FIXTURE = "schematic_items_all.bin"

LINE_ID = "a15339ab-2059-4a59-9b54-e2e0bf07bf66"
LABEL_ID = "1e81735b-f218-4510-b0d8-f3ecc9d5814f"
SYMBOL_C1_ID = "b294f277-ef21-404b-a36a-49cf3be65be8"
SYMBOL_U1_ID = "c214ab51-c653-4fb5-95f3-d6624696eecc"
SHEET_ID = "782c60f6-241e-4264-8f88-33116fab1ddd"
TEXT_ID = "654be8c6-4441-4b41-9c44-cc9ab1c50f12"
TEXT_BOX_ID = "837ed2d5-5387-4376-9f02-76088fa660d2"


@pytest.mark.anyio
async def test_mcp_get_schematic_items(mcp_integration) -> None:
    async with mcp_integration(ITEMS_FIXTURE) as server:
        result = await server.call_tool("get_schematic_items", {})

    assert result["ok"] is True
    assert result["status"] == "ok"
    assert result["retryable"] is False
    assert result["connected"] is True
    assert result["error"] is None
    assert result["unit"] == "mm"

    assert result["document"]["type"] == "DOCTYPE_SCHEMATIC"
    assert result["document"]["project"]["name"] == PROJECT_NAME
    # The sheet KiCad had open is not part of the query, so every sheet is read.
    assert "sheet_path" not in result["document"]

    assert result["item_type"] == "all"
    assert result["item_ids"] is None
    assert result["missing_item_ids"] == []
    assert result["count"] == 14
    assert result["summary"] == {
        "texts": 1,
        "text_boxes": 1,
        "lines": 4,
        "labels": 3,
        "symbols": 4,
        "sheets": 1,
    }

    items = {item["id"]: item for item in result["items"]}
    assert len(items) == result["count"]
    server.assert_complete()


@pytest.mark.anyio
async def test_mcp_get_schematic_items_by_id(mcp_integration) -> None:
    async with mcp_integration("schematic_items_by_id.bin") as server:
        result = await server.call_tool(
            "get_schematic_items",
            {"item_ids": [SYMBOL_C1_ID, SYMBOL_U1_ID]},
        )

    assert result["ok"] is True
    assert result["error"] is None
    assert result["count"] == 2
    assert result["summary"] == {"symbols": 2}
    assert result["missing_item_ids"] == []
    assert [item["id"] for item in result["items"]] == [SYMBOL_C1_ID, SYMBOL_U1_ID]
    server.assert_complete()


@pytest.mark.anyio
async def test_mcp_get_schematic_lines(mcp_integration) -> None:
    async with mcp_integration("schematic_items_lines.bin") as server:
        result = await server.call_tool("get_schematic_items", {"item_type": "lines"})

    assert result["ok"] is True
    assert result["error"] is None
    assert result["item_type"] == "line"
    assert result["count"] == 4
    assert result["summary"] == {"lines": 4}

    first = next(item for item in result["items"] if item["id"] == LINE_ID)
    assert first["type"] == "line"
    assert first["line_type"] == "SLT_WIRE"
    assert first["start"] == {"x_mm": 134.62, "y_mm": 85.09}
    assert first["end"] == {"x_mm": 134.62, "y_mm": 86.36}
    assert {item["line_type"] for item in result["items"]} == {"SLT_WIRE"}
    server.assert_complete()


@pytest.mark.anyio
async def test_mcp_get_schematic_text(mcp_integration) -> None:
    async with mcp_integration("schematic_items_text.bin") as server:
        result = await server.call_tool("get_schematic_items", {"item_type": "text"})

    assert result["ok"] is True
    assert result["error"] is None
    assert result["count"] == 2
    assert result["summary"] == {"texts": 1, "text_boxes": 1}

    items = {item["id"]: item for item in result["items"]}
    assert items[TEXT_ID] == {
        "type": "text",
        "id": TEXT_ID,
        "value": "IPC fixture note",
        "position": {"x_mm": 60.0, "y_mm": 60.0},
        "size": {"width_mm": 1.5, "height_mm": 1.5},
    }
    assert items[TEXT_BOX_ID] == {
        "type": "text_box",
        "id": TEXT_BOX_ID,
        "value": "IPC fixture text box",
        "top_left": {"x_mm": 60.0, "y_mm": 70.0},
        "bottom_right": {"x_mm": 90.0, "y_mm": 80.0},
    }
    server.assert_complete()


@pytest.mark.anyio
async def test_mcp_get_schematic_labels(mcp_integration) -> None:
    async with mcp_integration("schematic_items_labels.bin") as server:
        result = await server.call_tool("get_schematic_items", {"item_type": "labels"})

    assert result["ok"] is True
    assert result["error"] is None
    assert result["count"] == 3
    assert result["summary"] == {"labels": 3}

    types = sorted(item["type"] for item in result["items"])
    assert types == ["hierarchical_label", "label", "label"]

    local = next(item for item in result["items"] if item["id"] == LABEL_ID)
    assert local["text"] == "Label"
    assert local["spin_style"] == "SLSS_LEFT"
    assert local["position"] == {"x_mm": 171.45, "y_mm": 105.41}
    assert "shape" not in local

    hierarchical = next(
        item for item in result["items"] if item["type"] == "hierarchical_label"
    )
    assert hierarchical["text"] == "Sheet Pin"
    assert hierarchical["shape"] == "SLSH_INPUT"
    assert hierarchical["spin_style"] == "SLSS_RIGHT"
    server.assert_complete()


@pytest.mark.anyio
async def test_mcp_get_schematic_symbols(mcp_integration) -> None:
    async with mcp_integration("schematic_items_symbols.bin") as server:
        result = await server.call_tool("get_schematic_items", {"item_type": "symbols"})

    assert result["ok"] is True
    assert result["error"] is None
    assert result["count"] == 4
    assert result["summary"] == {"symbols": 4}

    by_reference = {item["reference"]: item for item in result["items"]}
    assert sorted(by_reference) == ["C1", "J1", "R1", "U1"]

    capacitor = by_reference["C1"]
    assert capacitor["id"] == SYMBOL_C1_ID
    assert capacitor["value"] == "GENERIC_CAPACITOR"
    assert capacitor["lib_id"] == "benri-projects:GENERIC_CAPACITOR"
    assert capacitor["unit"] == 1
    assert capacitor["position"] == {"x_mm": 152.4, "y_mm": 85.09}
    assert capacitor["orientation"] == "SSO_0"
    assert capacitor["mirror_x"] is False
    assert capacitor["mirror_y"] is False
    assert capacitor["dnp"] is False
    assert capacitor["exclude_from_bom"] is False
    assert capacitor["exclude_from_board"] is False
    assert capacitor["exclude_from_simulation"] is False

    resistor = by_reference["R1"]
    assert resistor["lib_id"] == "benri-projects-parts:R-0402-0R-1"
    assert resistor["value"] == "0"
    server.assert_complete()


@pytest.mark.anyio
async def test_mcp_get_schematic_sheet_symbols(mcp_integration) -> None:
    async with mcp_integration("schematic_items_sheet_symbols.bin") as server:
        result = await server.call_tool(
            "get_schematic_items", {"item_type": "sheet_symbols"}
        )

    assert result["ok"] is True
    assert result["item_type"] == "sheet"
    assert result["error"] is None
    assert result["count"] == 1
    assert result["summary"] == {"sheets": 1}
    assert result["items"] == [
        {
            "type": "sheet",
            "id": SHEET_ID,
            "name": "Sheet 2",
            "filename": "sheet2.kicad_sch",
            "page_number": "2",
            "position": {"x_mm": 134.62, "y_mm": 119.38},
            "size": {"width_mm": 12.7, "height_mm": 15.24},
            "pin_count": 0,
        }
    ]
    server.assert_complete()


@pytest.mark.anyio
async def test_mcp_get_schematic_hierarchy(mcp_integration) -> None:
    async with mcp_integration("schematic_hierarchy.bin") as server:
        result = await server.call_tool("get_schematic_hierarchy", {})

    assert result["ok"] is True
    assert result["error"] is None
    assert result["document"]["project"]["name"] == PROJECT_NAME

    root = result["root"]
    assert root["name"] == PROJECT_NAME
    assert root["filename"] == "super-proto-board.kicad_sch"
    assert root["page_number"] == "1"
    assert root["path_human_readable"] == "/"
    assert len(root["children"]) == 1

    child = root["children"][0]
    assert child["name"] == "Sheet 2"
    assert child["filename"] == "sheet2.kicad_sch"
    assert child["page_number"] == "2"
    assert child["path_human_readable"] == "/Sheet 2/"
    assert child["children"] == []

    assert result["sheets"] == [root]
    assert result["sheet_count"] == 2
    assert result["all_sheets"] == [
        {
            "name": PROJECT_NAME,
            "page_number": "1",
            "path_human_readable": "/",
        },
        {
            "name": "Sheet 2",
            "page_number": "2",
            "path_human_readable": "/Sheet 2/",
        },
    ]
    server.assert_complete()


@pytest.mark.anyio
async def test_mcp_get_schematic_items_rejects_unknown_type(mcp_no_kicad) -> None:
    async with mcp_no_kicad() as server:
        result = await server.call_tool("get_schematic_items", {"item_type": "pcb_pad"})

    assert result["ok"] is False
    assert result["status"] == "invalid_request"
    assert result["connected"] is False
    assert "Unsupported schematic item type" in result["error"]


@pytest.mark.anyio
async def test_mcp_get_schematic_items_rejects_empty_ids(mcp_no_kicad) -> None:
    async with mcp_no_kicad() as server:
        result = await server.call_tool("get_schematic_items", {"item_ids": []})

    assert result["ok"] is False
    assert result["status"] == "invalid_request"
    assert result["error"] == "item_ids must not be empty"
