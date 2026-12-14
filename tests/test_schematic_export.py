"""Integration tests for schematic exports through the MCP server."""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.integration

PDF_PATH = "/tmp/kicad/fixtures/schematic.pdf"
BOM_PATH = "/tmp/kicad/fixtures/schematic-bom.csv"


@pytest.mark.anyio
async def test_mcp_export_schematic_pdf(mcp_integration) -> None:
    async with mcp_integration("schematic_export_pdf.bin") as server:
        result = await server.call_tool(
            "export_schematic_pdf", {"output_file": PDF_PATH}
        )

    assert result["ok"] is True
    assert result["error"] is None
    assert result["connected"] is True
    assert result["output_file"] == PDF_PATH
    assert result["document"]["type"] == "DOCTYPE_SCHEMATIC"

    job = result["job"]
    assert job["status"] == "JS_SUCCESS"
    assert job["succeeded"] is True
    assert job["output_paths"] == [PDF_PATH]
    assert job["message"] == ""
    server.assert_complete()


@pytest.mark.anyio
async def test_mcp_export_schematic_bom(mcp_integration) -> None:
    async with mcp_integration("schematic_export_bom.bin") as server:
        result = await server.call_tool(
            "export_schematic_bom",
            {"output_file": BOM_PATH, "preset_name": "Grouped By Value"},
        )

    assert result["ok"] is True
    assert result["error"] is None
    assert result["output_file"] == BOM_PATH
    assert result["preset_name"] == "Grouped By Value"

    job = result["job"]
    assert job["status"] == "JS_SUCCESS"
    assert job["succeeded"] is True
    assert job["output_paths"] == [BOM_PATH]
    assert job["message"] == ""
    server.assert_complete()
