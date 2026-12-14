"""Open a library item in its editor through the IPC library command."""

from __future__ import annotations

from typing import Any

from kipy import KiCad
from kipy.proto.common.types import DocumentType

from kicad_minimal_mcp.app import mcp
from kicad_minimal_mcp.documents import (
    DocumentTypeName,
    document_to_dict,
    normalise_document_type,
)
from kicad_minimal_mcp.identifiers import LibraryId
from kicad_minimal_mcp.results import ToolResult
from kicad_minimal_mcp.tools.runner import run_tool

OPENABLE = {
    DocumentTypeName.SYMBOL: DocumentType.DOCTYPE_SYMBOL,
    DocumentTypeName.FOOTPRINT: DocumentType.DOCTYPE_FOOTPRINT,
}
"""The document types ``OpenLibraryItem`` serves."""


@mcp.tool()
def open_library_item(lib_id: str, document_type: str = "symbol") -> dict[str, Any]:
    """Open a library symbol or footprint in its editor.

    This is KiCad's ``OpenLibraryItem`` command: it loads ``Library:Name`` into
    the symbol editor or the footprint editor, which must already be open. It is
    the supported way to get a library item into an editor, and it is what makes
    a newly written library file usable: ``get_symbol_items`` and
    ``write_symbol_items`` operate on the item that is open, and the same holds
    for the footprint tools.

    ``document_type`` accepts ``symbol`` or ``footprint``. The result reports
    the document KiCad now has open, or ``document: null`` when the editor did
    not list the item after the command.
    """
    result = ToolResult(
        body={
            "lib_id": None,
            "document_type": None,
            "opened": False,
            "document": None,
        }
    )

    requested = normalise_document_type(document_type)
    kind = OPENABLE.get(requested) if requested is not None else None

    if requested is None or kind is None:
        raise ValueError("document_type must be 'symbol' or 'footprint'")

    target = LibraryId.parse(lib_id)
    result.body["lib_id"] = str(target)
    result.body["document_type"] = str(requested)

    def open_item(kicad: KiCad) -> None:
        kicad.open_library_item(target.library_nickname, target.entry_name, kind)
        result.connected = True

        for document in kicad.get_open_documents(kind):
            if LibraryId.from_document(document) == target:
                result.body["document"] = document_to_dict(document)
                break

        result.body["opened"] = True

    return run_tool(result, open_item)
