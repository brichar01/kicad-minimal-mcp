"""Read and write the 3D models of a library footprint file."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from kipy import KiCad

from kicad_minimal_mcp.app import mcp
from kicad_minimal_mcp.identifiers import LibraryId
from kicad_minimal_mcp.library import footprint_settings as settings_blocks
from kicad_minimal_mcp.library import models as model_blocks
from kicad_minimal_mcp.library import tables
from kicad_minimal_mcp.library.tables import LibraryKind
from kicad_minimal_mcp.results import ToolResult
from kicad_minimal_mcp.tools.runner import run_tool


def _missing_files(entries: list[model_blocks.Model]) -> list[str]:
    """Return the absolute model paths that do not exist on disk.

    A path holding a ``${VARIABLE}`` reference is left to KiCad to resolve.
    """
    missing: list[str] = []

    for entry in entries:
        if "${" in entry.filename:
            continue

        path = Path(entry.filename)

        if path.is_absolute() and not path.exists():
            missing.append(entry.filename)

    return missing


def _library(location: tables.LibraryLocation) -> dict[str, Any]:
    return {
        "nickname": location.nickname,
        "table": str(location.table),
        "uri": location.uri,
    }


@mcp.tool()
def get_footprint_models(lib_id: str) -> dict[str, Any]:
    """Read the 3D models attached to a library footprint, from its file.

    The IPC API cannot read models out of the footprint editor document, so this
    reads the ``(model ...)`` blocks of the ``.kicad_mod`` file the library table
    points at. The entries have the ``kiapi.board.types.Footprint3DModel``
    shape: ``filename``, ``scale``, ``rotation``, ``offset``, ``visible``, and
    ``opacity``, with ``x``/``y``/``z`` fields in each vector. ``offset`` is in
    millimetres, ``rotation`` in degrees, and ``scale`` is a factor.

    ``lib_id`` is ``Library:Name``; the library is found through the
    ``fp-lib-table`` files under KiCad's configuration directory
    (``KICAD_CONFIG_HOME``, ``$XDG_CONFIG_HOME/kicad``, or ``~/.config/kicad``),
    newest version first.
    """
    result = ToolResult(
        body={
            "footprint": None,
            "library": None,
            "file": None,
            "count": 0,
            "models": [],
        }
    )

    target = LibraryId.parse(lib_id)

    def read(_kicad: KiCad) -> None:
        location = tables.resolve(
            LibraryKind.FOOTPRINT, target.library_nickname, target.entry_name
        )
        path = location.path
        entries = model_blocks.read_models(
            path.read_text(encoding="utf-8"), target.entry_name
        )
        result.body.update(
            {
                "footprint": str(target),
                "library": _library(location),
                "file": str(path),
                "count": len(entries),
                "models": [entry.to_payload() for entry in entries],
            }
        )

    return run_tool(result, read)


@mcp.tool()
def get_footprint_settings(lib_id: str) -> dict[str, Any]:
    """Read a library footprint's mounting style and mask expansion, from its file.

    These are settings of the footprint itself rather than of any child item,
    and KiCad 11 exposes neither over IPC. This reads the top-level
    ``(attr ...)`` and ``(solder_mask_margin ...)`` forms of the
    ``.kicad_mod`` file the library table points at. ``lib_id`` is
    ``Library:Name``; the library is found through the ``fp-lib-table`` files
    under KiCad's configuration directory.
    """
    result = ToolResult(
        body={
            "footprint": None,
            "library": None,
            "file": None,
            "settings": None,
        }
    )

    target = LibraryId.parse(lib_id)

    def read(_kicad: KiCad) -> None:
        location = tables.resolve(
            LibraryKind.FOOTPRINT, target.library_nickname, target.entry_name
        )
        path = location.path
        settings = settings_blocks.read_settings(
            path.read_text(encoding="utf-8"), target.entry_name
        )
        result.body.update(
            {
                "footprint": str(target),
                "library": _library(location),
                "file": str(path),
                "settings": settings.to_payload(),
            }
        )

    return run_tool(result, read)


@mcp.tool()
def write_footprint_settings(
    lib_id: str,
    mounting_style: str | None = None,
    solder_mask_margin_mm: float | None = None,
) -> dict[str, Any]:
    """Set a library footprint's mounting style and mask expansion, in its file.

    ``mounting_style`` accepts ``smd``, ``through_hole`` (also ``through-hole``
    or ``tht``), ``unspecified`` or ``unknown``. ``unspecified`` and ``unknown``
    write no mounting token. ``solder_mask_margin_mm`` is the footprint-level
    solder mask expansion. A value left ``None`` is unchanged.

    KiCad 11 has no IPC command for a footprint's own attributes or design-rule
    overrides: the footprint editor's item commands only see child items, and a
    whole-footprint update is refused there. This writes the top-level
    ``(attr ...)`` and ``(solder_mask_margin ...)`` forms of the
    ``.kicad_mod`` file instead, replacing only those forms and leaving the rest
    of the footprint byte-for-byte as it was. Write it after the footprint's
    items are final: ``write_footprint_items`` saves the open footprint through
    KiCad, and that save rewrites the file from the editor's copy. A running
    KiCad is asked to reload the library afterwards.
    """
    result = ToolResult(
        body={
            "footprint": None,
            "library": None,
            "file": None,
            "written": False,
            "previous": None,
            "settings": None,
            "reloaded": False,
            "reload_error": None,
        }
    )

    target = LibraryId.parse(lib_id)
    style = (
        None
        if mounting_style is None
        else settings_blocks.normalise_mounting_style(mounting_style)
    )

    if solder_mask_margin_mm is not None and solder_mask_margin_mm < 0:
        raise ValueError("solder_mask_margin_mm must not be negative")

    def write(kicad: KiCad) -> None:
        location = tables.resolve(
            LibraryKind.FOOTPRINT, target.library_nickname, target.entry_name
        )
        path = location.path
        original = path.read_text(encoding="utf-8")
        previous = settings_blocks.read_settings(original, target.entry_name)
        settings = settings_blocks.FootprintSettings(
            mounting_style=(
                previous.mounting_style if mounting_style is None else style
            ),
            other_attributes=previous.other_attributes,
            solder_mask_margin_mm=(
                previous.solder_mask_margin_mm
                if solder_mask_margin_mm is None
                else solder_mask_margin_mm
            ),
        )
        updated = settings_blocks.write_settings(original, settings, target.entry_name)
        tables.write_text(path, updated)

        result.body.update(
            {
                "footprint": str(target),
                "library": _library(location),
                "file": str(path),
                "written": True,
                "previous": previous.to_payload(),
                "settings": settings.to_payload(),
            }
        )

        reload = tables.reload_library(kicad, LibraryKind.FOOTPRINT, location.nickname)
        result.connected = reload.reached
        result.body["reloaded"] = reload.loaded
        result.body["reload_error"] = reload.error

    return run_tool(result, write)


@mcp.tool()
def write_footprint_models(
    lib_id: str,
    models: list[dict[str, Any]],
) -> dict[str, Any]:
    """Replace the 3D models attached to a library footprint, in its file.

    ``models`` is the complete list, in the ``Footprint3DModel`` shape that
    :func:`get_footprint_models` returns; an empty list removes every model.
    Each entry needs ``filename`` and accepts ``scale`` (factor, default 1 1 1),
    ``rotation`` (degrees, default 0 0 0), ``offset`` (millimetres, default
    0 0 0), ``visible`` (default true), and ``opacity`` (0 to 1, default 1).
    Vectors are objects with ``x``, ``y``, and ``z``.

    KiCad 11 has no IPC command for a footprint model: the footprint editor's
    item commands cannot see them, and a whole-footprint replace is refused
    there. This writes the ``(model ...)`` blocks of the ``.kicad_mod`` file
    instead, replacing only those blocks and leaving the rest of the footprint
    byte-for-byte as it was.

    Write models after the footprint's items are final. ``write_footprint_items``
    saves the open footprint through KiCad, and that save rewrites the file from
    the editor's copy, which does not carry models; an open footprint that is
    saved after this call loses the models. Reopen the library entry after
    writing, or write models last.

    A running KiCad is asked to reload the library afterwards; ``reloaded``
    reports whether that happened, and the file is already written either way.
    ``missing_files`` lists absolute model paths that do not exist on disk.
    """
    result = ToolResult(
        body={
            "footprint": None,
            "library": None,
            "file": None,
            "written": False,
            "previous_count": 0,
            "count": 0,
            "models": [],
            "missing_files": [],
            "reloaded": False,
            "reload_error": None,
        }
    )

    target = LibraryId.parse(lib_id)
    entries = [
        model_blocks.Model.parse(item, f"models[{index}]")
        for index, item in enumerate(models)
    ]

    def write(kicad: KiCad) -> None:
        location = tables.resolve(
            LibraryKind.FOOTPRINT, target.library_nickname, target.entry_name
        )
        path = location.path
        original = path.read_text(encoding="utf-8")
        previous = model_blocks.read_models(original, target.entry_name)
        updated = model_blocks.write_models(original, entries, target.entry_name)
        tables.write_text(path, updated)

        result.body.update(
            {
                "footprint": str(target),
                "library": _library(location),
                "file": str(path),
                "written": True,
                "previous_count": len(previous),
                "count": len(entries),
                "models": [entry.to_payload() for entry in entries],
                "missing_files": _missing_files(entries),
            }
        )

        reload = tables.reload_library(kicad, LibraryKind.FOOTPRINT, location.nickname)
        result.connected = reload.reached
        result.body["reloaded"] = reload.loaded
        result.body["reload_error"] = reload.error

    return run_tool(result, write)
