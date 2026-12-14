"""Saving a footprint that has no library entry yet.

Both fixtures were recorded from the workspace nightly with a new footprint open
in the footprint editor (File > New Footprint): KiCad reports it as
``benri-projects:Untitled``, the placeholder entry name that marks unsaved work.

Recorded with the footprint open::

    uv run python tests/test_harness/record_ipc_fixture.py open-documents \\
        tests/test_harness/ipc_recordings/open_documents_untitled_footprint.bin \\
        --document-type footprint
    uv run python tests/test_harness/record_ipc_fixture.py save-footprint-as \\
        tests/test_harness/ipc_recordings/save_footprint_as.bin \\
        --target benri-projects:IPC_SAVE_AS_TEST
"""

from __future__ import annotations

from typing import Any

import pytest

pytestmark = pytest.mark.integration

TARGET_LIBRARY = "benri-projects"
TARGET_NAME = "IPC_SAVE_AS_TEST"
TARGET = f"{TARGET_LIBRARY}:{TARGET_NAME}"

PLACEHOLDER_LIB_ID = "benri-projects:Untitled"


@pytest.mark.anyio
async def test_mcp_save_footprint_as_names_unnamed_footprint(mcp_integration) -> None:
    async with mcp_integration("save_footprint_as.bin") as server:
        result = await server.call_tool(
            "save_footprint_as",
            {"library": TARGET_LIBRARY, "name": TARGET_NAME},
        )

    assert result["ok"] is True
    assert result["status"] == "ok"
    assert result["retryable"] is False
    assert result["connected"] is True
    assert result["error"] is None
    assert result["saved"] is True
    assert result["target"] == TARGET
    assert result["library"] == TARGET_LIBRARY
    assert result["name"] == TARGET_NAME

    source = result["footprint"]
    assert source["type"] == "DOCTYPE_FOOTPRINT"
    assert source["lib_id"]["lib_id"] == PLACEHOLDER_LIB_ID
    assert source["lib_id"]["entry_name"] == "Untitled"

    server.assert_complete()


@pytest.mark.anyio
async def test_mcp_write_unnamed_footprint_refuses_to_save(mcp_integration) -> None:
    async with mcp_integration("open_documents_untitled_footprint.bin") as server:
        result = await server.call_tool(
            "write_footprint_items",
            {"items": []},
        )

    assert result["ok"] is False
    assert result["status"] == "invalid_request"
    assert result["saved"] is False
    assert result["error"] is not None
    assert "save_footprint_as" in result["error"]
    assert result["footprint"]["lib_id"]["lib_id"] == PLACEHOLDER_LIB_ID

    server.assert_complete()


@pytest.mark.anyio
@pytest.mark.parametrize(
    "arguments",
    [
        {"library": "", "name": TARGET_NAME},
        {"library": TARGET_LIBRARY, "name": ""},
        {"library": "benri", "name": "projects:QFN"},
    ],
)
async def test_mcp_save_footprint_as_rejects_bad_target(
    mcp_no_kicad: Any,
    arguments: dict[str, str],
) -> None:
    async with mcp_no_kicad() as server:
        result = await server.call_tool("save_footprint_as", arguments)

    assert result["ok"] is False
    assert result["status"] == "invalid_request"
    assert result["saved"] is False
    assert result["connected"] is False
