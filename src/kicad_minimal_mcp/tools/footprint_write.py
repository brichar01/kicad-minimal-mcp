"""Footprint item write tools."""

from __future__ import annotations

from typing import Any

from google.protobuf.empty_pb2 import Empty
from kipy import KiCad
from kipy.proto.common.commands import editor_commands_pb2
from kipy.proto.common.types import DocumentSpecifier

from kicad_minimal_mcp.app import mcp
from kicad_minimal_mcp.documents import document_to_dict, find_footprint_document
from kicad_minimal_mcp.footprint.editor import (
    apply_item_specs,
    delete_items_by_id,
    footprint_editor,
)
from kicad_minimal_mcp.footprint.items import parse_item_spec
from kicad_minimal_mcp.identifiers import LibraryId
from kicad_minimal_mcp.results import Status, ToolResult
from kicad_minimal_mcp.tools.runner import (
    open_document,
    requested_library_id,
    run_tool,
)

UNTITLED_FOOTPRINT_NAME = "Untitled"
"""Entry name ``CreateNewFootprint`` gives a footprint that has not been named."""


def _is_unsaved(library_id: LibraryId | None) -> bool:
    """Return whether the footprint has no library entry of its own yet.

    A new footprint is created with the placeholder name ``Untitled``. When the
    library tree has a selection it is reported as ``Library:Untitled``; with no
    selection the nickname is empty too. Both are unsaved work rather than a
    library entry.
    """
    if library_id is None or not library_id.entry_name:
        return True

    return library_id.entry_name == UNTITLED_FOOTPRINT_NAME


def _refuse_unnamed_save(document: DocumentSpecifier, save: bool) -> None:
    """Reject a save that would persist an unnamed footprint.

    ``SaveDocument`` on a new footprint writes the placeholder ``Untitled``
    entry into the library, replacing any earlier one. With no library selected
    it instead calls ``FOOTPRINT_EDIT_FRAME::SaveFootprintAs``, which opens a
    modal dialog on KiCad's GUI thread; that dialog is raised from inside the
    IPC request, so the call hangs until a human answers it.
    """
    if save and _is_unsaved(LibraryId.from_document(document)):
        raise ValueError(
            "the open footprint has no library entry yet; write it with "
            "save=False and then call save_footprint_as to give it a name"
        )


def _save_target(library: str, name: str) -> LibraryId:
    """Return the ``Library:Name`` entry to write, rejecting an ambiguous split."""
    target = LibraryId(library.strip(), name.strip())

    if not target.library_nickname or not target.entry_name:
        raise ValueError("library and name must both be given")

    if ":" in target.library_nickname or ":" in target.entry_name:
        raise ValueError("library and name must not contain ':'")

    return target


@mcp.tool()
def delete_footprint_items(
    item_ids: list[str],
    lib_id: str | None = None,
    save: bool = True,
) -> dict[str, Any]:
    """Delete footprint items by UUID using an atomic IPC commit.

    ``item_ids`` are the ``id`` values returned by :func:`get_footprint_items`.
    Mandatory footprint fields cannot be deleted; KiCad rejects those deletions
    at the IPC layer. Every requested ID is reported in ``deleted_items`` with
    the status KiCad returned and whether the item is actually gone afterwards,
    because a field can report ``IDS_OK`` and still remain in the footprint.
    """
    result = ToolResult(
        body={
            "applied": False,
            "committed": False,
            "footprint": None,
            "item_ids": item_ids,
            "saved": False,
            "removed_count": 0,
            "not_removed_count": 0,
            "deleted_items": [],
            "final_count": 0,
            "final_summary": {},
        }
    )

    def delete(kicad: KiCad) -> None:
        document = open_document(
            kicad,
            find_footprint_document,
            requested_library_id(lib_id),
            noun="footprint",
            unavailable_status=Status.FOOTPRINT_UNAVAILABLE,
        )
        result.connected = True
        result.body["footprint"] = document_to_dict(document)
        _refuse_unnamed_save(document, save)

        editor = footprint_editor(kicad, document)
        result.body.update(delete_items_by_id(editor, item_ids, save=save).to_payload())

    return run_tool(result, delete)


@mcp.tool()
def write_footprint_items(
    items: list[dict[str, Any]],
    lib_id: str | None = None,
    replace_existing: bool = False,
    save: bool = True,
) -> dict[str, Any]:
    """Write items into an open footprint using an atomic IPC commit.

    ``items`` uses the same shape as the ``items`` returned by
    :func:`get_footprint_items`. Supported item types are ``pad``, ``field``,
    ``text``, ``text_box``, and ``graphic`` (segment, arc, circle, rectangle, or
    bezier). Existing mandatory fields are updated by ``field_id`` or, when no
    ``field_id`` is given, by ``name``; field ids follow KiCad's ``FIELD_T``
    enum, where ``USER`` is 0. Other specs that include an ``id`` update that
    existing item; specs without an ``id`` are created with new UUIDs. Pad
    ``copper_layers`` entries accept ``shape`` (``PSS_CIRCLE``, ``PSS_RECTANGLE``,
    ``PSS_OVAL``, ``PSS_ROUNDRECT``, ``PSS_CHAMFEREDRECT``, ``PSS_TRAPEZOID``,
    ``PSS_CUSTOM``), ``size``, ``offset``, and ``corner_rounding_ratio`` for the
    rect shapes.
    """
    result = ToolResult(
        body={
            "applied": False,
            "committed": False,
            "footprint": None,
            "replace_existing": replace_existing,
            "saved": False,
            "removed_count": 0,
            "updated_count": 0,
            "created_count": 0,
            "final_count": 0,
            "final_summary": {},
        }
    )

    def write(kicad: KiCad) -> None:
        document = open_document(
            kicad,
            find_footprint_document,
            requested_library_id(lib_id),
            noun="footprint",
            unavailable_status=Status.FOOTPRINT_UNAVAILABLE,
        )
        result.connected = True
        result.body["footprint"] = document_to_dict(document)
        _refuse_unnamed_save(document, save)

        specs = [parse_item_spec(item) for item in items]
        editor = footprint_editor(kicad, document)
        result.body.update(
            apply_item_specs(
                editor,
                specs,
                replace_existing=replace_existing,
                save=save,
            ).to_payload()
        )

    return run_tool(result, write)


@mcp.tool()
def save_footprint_as(
    library: str,
    name: str,
    lib_id: str | None = None,
) -> dict[str, Any]:
    """Save the open footprint into a library entry, creating or replacing it.

    ``library`` is the library nickname and ``name`` the footprint name; the
    pair is the target of KiCad's ``SaveCopyOfDocument`` command. The command
    writes a copy of the open footprint to that entry and leaves the editor
    document as it was, so an untitled footprint stays untitled until its saved
    entry is reopened. The entry is replaced if it already exists.

    This is how a new footprint is persisted. The footprint editor has no
    blank-item creation command, and a new footprint carries the placeholder
    entry ``Untitled`` (or an empty library id when no library is selected).
    Saving that with ``save=True`` either writes the placeholder into the
    library or opens the modal Save As dialog, so the write tools refuse it.
    Create the blank footprint in the editor, write its items with
    ``save=False``, then call this with ``library="benri-projects"``.

    ``lib_id`` optionally selects the source footprint. It cannot name the
    target, because an untitled source has no library id.
    """
    result = ToolResult(
        body={
            "footprint": None,
            "library": library,
            "name": name,
            "target": None,
            "saved": False,
        }
    )

    def save_as(kicad: KiCad) -> None:
        target = _save_target(library, name)
        result.body["target"] = str(target)

        document = open_document(
            kicad,
            find_footprint_document,
            requested_library_id(lib_id),
            noun="footprint",
            unavailable_status=Status.FOOTPRINT_UNAVAILABLE,
        )
        result.connected = True
        result.body["footprint"] = document_to_dict(document)

        command = editor_commands_pb2.SaveCopyOfDocument()
        command.document.CopyFrom(document)
        command.path = str(target)
        kicad._client.send(command, Empty)
        result.body["saved"] = True

    return run_tool(result, save_as)
