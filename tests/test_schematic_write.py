"""Integration tests for schematic writes through the MCP server."""

from __future__ import annotations

from typing import Any

import pytest

pytestmark = pytest.mark.integration

# The note the write fixtures were recorded with: value, position, and text size
# are what the recorded CreateItems payload contains.
NOTE = "IPC fixture created text"
UPDATED_NOTE = "IPC fixture updated text"
NOTE_POSITION = {"x_mm": 60.0, "y_mm": 60.0}
UPDATED_NOTE_POSITION = {"x_mm": 62.0, "y_mm": 64.0}

CREATED_TEXT_ID = "89388f12-01ce-4133-8941-1beff5589000"
UPDATED_TEXT_ID = "5b2ae9d9-14e6-4472-8ab4-c5f777bdf455"


def note_spec(**overrides: Any) -> dict[str, Any]:
    spec: dict[str, Any] = {
        "type": "text",
        "value": NOTE,
        "position": NOTE_POSITION,
        "size": {"width_mm": 1.5, "height_mm": 1.5},
    }
    spec.update(overrides)

    return spec


@pytest.mark.anyio
async def test_mcp_write_schematic_items_creates(mcp_integration) -> None:
    async with mcp_integration("schematic_write_items_create.bin") as server:
        result = await server.call_tool(
            "write_schematic_items", {"items": [note_spec()]}
        )

    assert result["ok"] is True
    assert result["error"] is None
    assert result["applied"] is True
    assert result["committed"] is True
    assert result["saved"] is False
    assert result["dry_run"] is False
    assert result["updated_count"] == 0
    assert result["created_count"] == 1
    assert result["created_items"] == [
        {
            "type": "text",
            "id": CREATED_TEXT_ID,
            "value": NOTE,
            "position": NOTE_POSITION,
            "size": {"width_mm": 1.5, "height_mm": 1.5},
        }
    ]
    # The result reports the written item groups after the edit, not the whole
    # schematic, so the final count is the text items only.
    assert result["final_count"] == 1
    assert result["final_summary"] == {"texts": 1}
    server.assert_complete()


@pytest.mark.anyio
async def test_mcp_write_schematic_items_updates(mcp_integration) -> None:
    async with mcp_integration("schematic_write_items_update.bin") as server:
        result = await server.call_tool(
            "write_schematic_items",
            {
                "items": [
                    {
                        "type": "text",
                        "id": UPDATED_TEXT_ID,
                        "value": UPDATED_NOTE,
                        "position": UPDATED_NOTE_POSITION,
                    }
                ]
            },
        )

    assert result["ok"] is True
    assert result["error"] is None
    assert result["applied"] is True
    assert result["committed"] is True
    assert result["updated_count"] == 1
    assert result["created_count"] == 0
    assert result["created_items"] == []
    assert result["final_count"] == 1
    assert result["final_summary"] == {"texts": 1}
    server.assert_complete()


@pytest.mark.anyio
async def test_mcp_write_schematic_items_pushes_one_commit(mcp_integration) -> None:
    async with mcp_integration("schematic_commit_push.bin") as server:
        result = await server.call_tool(
            "write_schematic_items",
            {
                "commit_message": "IPC fixture commit",
                "items": [
                    {"type": "text", "id": UPDATED_TEXT_ID, "value": UPDATED_NOTE},
                    {
                        "type": "text",
                        "id": UPDATED_TEXT_ID,
                        "position": UPDATED_NOTE_POSITION,
                    },
                ],
            },
        )

    assert result["ok"] is True
    assert result["error"] is None
    assert result["applied"] is True
    assert result["committed"] is True
    assert result["updated_count"] == 2
    assert result["created_count"] == 0
    assert result["final_count"] == 1
    server.assert_complete()


@pytest.mark.anyio
async def test_mcp_write_schematic_items_dry_run_drops_commit(mcp_integration) -> None:
    async with mcp_integration("schematic_commit_drop.bin") as server:
        result = await server.call_tool(
            "write_schematic_items",
            {"items": [note_spec()], "dry_run": True},
        )

    assert result["ok"] is True
    assert result["error"] is None
    assert result["dry_run"] is True
    assert result["applied"] is False
    assert result["committed"] is False
    assert result["saved"] is False
    assert result["created_count"] == 1
    # The dropped commit leaves the document as it was: the pre-existing note is
    # all the text read-back finds.
    assert result["final_count"] == 1
    assert result["final_summary"] == {"texts": 1}
    server.assert_complete()


@pytest.mark.anyio
async def test_mcp_delete_schematic_items(mcp_integration) -> None:
    async with mcp_integration("schematic_delete_items.bin") as server:
        result = await server.call_tool(
            "delete_schematic_items", {"item_ids": [CREATED_TEXT_ID]}
        )

    assert result["ok"] is True
    assert result["error"] is None
    assert result["applied"] is True
    assert result["committed"] is True
    assert result["saved"] is False
    assert result["item_ids"] == [CREATED_TEXT_ID]
    assert result["deleted_items"] == [
        {
            "item_id": CREATED_TEXT_ID,
            "status": "IDS_OK",
            "removed": True,
        }
    ]
    assert result["removed_count"] == 1
    assert result["not_removed_count"] == 0
    assert result["final_count"] == 12
    assert result["final_summary"] == {
        "lines": 4,
        "labels": 3,
        "symbols": 4,
        "sheets": 1,
    }
    server.assert_complete()


@pytest.mark.anyio
async def test_mcp_write_schematic_items_mixed_types(mcp_integration) -> None:
    items = [
        {
            "type": "line",
            "start": {"x_mm": 40.0, "y_mm": 40.0},
            "end": {"x_mm": 60.0, "y_mm": 40.0},
        },
        {
            "type": "junction",
            "position": {"x_mm": 50.0, "y_mm": 45.0},
            "diameter_mm": 0.9144,
        },
        {
            "type": "no_connect",
            "position": {"x_mm": 70.0, "y_mm": 50.0},
            "size_mm": 1.27,
        },
        {
            "type": "bus_entry",
            "position": {"x_mm": 50.0, "y_mm": 60.0},
            "offset": {"x_mm": 2.54, "y_mm": 2.54},
        },
        {
            "type": "label",
            "text": "IPC_FIXTURE_NET",
            "position": {"x_mm": 60.0, "y_mm": 40.0},
        },
        {
            "type": "global_label",
            "text": "IPC_FIXTURE_GLOBAL",
            "position": {"x_mm": 40.0, "y_mm": 40.0},
            "shape": "SLSH_OUTPUT",
        },
        {
            "type": "text_box",
            "value": "IPC fixture box",
            "top_left": {"x_mm": 80.0, "y_mm": 60.0},
            "bottom_right": {"x_mm": 100.0, "y_mm": 70.0},
        },
    ]

    async with mcp_integration("schematic_write_items_mixed.bin") as server:
        result = await server.call_tool("write_schematic_items", {"items": items})

    assert result["ok"] is True
    assert result["error"] is None
    assert result["created_count"] == 7
    assert result["updated_count"] == 0

    created = result["created_items"]
    assert [item["type"] for item in created] == [
        "line",
        "junction",
        "no_connect",
        "bus_entry",
        "label",
        "global_label",
        "text_box",
    ]
    assert created[0]["line_type"] == "SLT_WIRE"
    assert created[0]["start"] == {"x_mm": 40.0, "y_mm": 40.0}
    assert created[1]["diameter_mm"] == 0.9144
    assert created[2]["size_mm"] == 1.27
    assert created[3]["entry_type"] == "BET_WIRE_TO_BUS"
    assert created[3]["offset"] == {"x_mm": 2.54, "y_mm": 2.54}
    assert created[4]["text"] == "IPC_FIXTURE_NET"
    assert created[5]["shape"] == "SLSH_OUTPUT"
    assert created[6]["value"] == "IPC fixture box"

    # KiCad prunes a junction that joins fewer than three wires, so the commit
    # removes the one this call created. Everything else survives.
    assert result["final_summary"] == {
        "bus_entries": 1,
        "labels": 5,
        "lines": 5,
        "no_connects": 1,
        "text_boxes": 1,
    }
    assert result["final_count"] == 13
    server.assert_complete()


@pytest.mark.anyio
async def test_mcp_save_schematic(mcp_integration) -> None:
    async with mcp_integration("schematic_save.bin") as server:
        result = await server.call_tool("save_schematic", {})

    assert result["ok"] is True
    assert result["error"] is None
    assert result["saved"] is True
    assert result["reverted"] is False
    assert result["document"]["type"] == "DOCTYPE_SCHEMATIC"
    server.assert_complete()


@pytest.mark.anyio
async def test_mcp_revert_schematic(mcp_integration) -> None:
    async with mcp_integration("schematic_revert.bin") as server:
        result = await server.call_tool("revert_schematic", {})

    assert result["ok"] is True
    assert result["error"] is None
    assert result["reverted"] is True
    assert result["saved"] is False
    server.assert_complete()


@pytest.mark.anyio
async def test_mcp_place_schematic_symbol(mcp_integration) -> None:
    async with mcp_integration("schematic_place_symbol.bin") as server:
        result = await server.call_tool(
            "place_schematic_symbol",
            {
                "lib_id": "benri-projects:GENERIC_RESISTOR",
                "position": {"x_mm": 50.0, "y_mm": 50.0},
            },
        )

    assert result["ok"] is True
    assert result["error"] is None
    assert result["saved"] is False

    symbol = result["symbol"]
    assert symbol["id"] == "06679dcd-2184-4c11-984f-e63419dd2db3"
    assert symbol["reference"] == "R2"
    assert symbol["value"] == "GENERIC_RESISTOR"
    assert symbol["lib_id"] == "benri-projects:GENERIC_RESISTOR"
    assert symbol["unit"] == 1
    assert symbol["position"] == {"x_mm": 50.0, "y_mm": 50.0}
    assert symbol["orientation"] == "SSO_0"
    assert symbol["dnp"] is False
    server.assert_complete()


@pytest.mark.anyio
async def test_mcp_write_schematic_items_rejects_read_only_type(mcp_no_kicad) -> None:
    async with mcp_no_kicad() as server:
        result = await server.call_tool(
            "write_schematic_items",
            {"items": [{"type": "symbol", "id": UPDATED_TEXT_ID}]},
        )

    assert result["ok"] is False
    assert result["status"] == "invalid_request"
    assert "read-only" in result["error"]


@pytest.mark.anyio
async def test_mcp_write_schematic_items_rejects_empty_list(mcp_no_kicad) -> None:
    async with mcp_no_kicad() as server:
        result = await server.call_tool("write_schematic_items", {"items": []})

    assert result["ok"] is False
    assert result["status"] == "invalid_request"
    assert result["error"] == "items must contain at least one item specification"


@pytest.mark.anyio
async def test_mcp_delete_schematic_items_rejects_empty_ids(mcp_no_kicad) -> None:
    async with mcp_no_kicad() as server:
        result = await server.call_tool("delete_schematic_items", {"item_ids": []})

    assert result["ok"] is False
    assert result["status"] == "invalid_request"
    assert result["error"] == "item_ids must not be empty"
