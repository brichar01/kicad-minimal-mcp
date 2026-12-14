"""Symbol SVG export tool, wrapping ``kicad-cli sym export svg``."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

from kipy import KiCad

from kicad_minimal_mcp.app import mcp
from kicad_minimal_mcp.documents import document_to_dict, find_symbol_document
from kicad_minimal_mcp.identifiers import LibraryId
from kicad_minimal_mcp.library import tables
from kicad_minimal_mcp.library.tables import LibraryKind
from kicad_minimal_mcp.results import Status, ToolResult
from kicad_minimal_mcp.tools.runner import (
    ToolError,
    open_document,
    requested_library_id,
    run_tool,
)

CLI_VARIABLE = "KICAD_CLI"
"""Environment override for the ``kicad-cli`` binary the export runs."""

CLI_NAME = "kicad-cli"

CLI_TIMEOUT_S = 120.0
"""How long the plot may take before the call is aborted."""


def _cli() -> str:
    """Return the ``kicad-cli`` to run, or raise a ``ToolError``.

    KiCad 11 has no IPC command for plotting a symbol: the symbol SVG export is
    a command-line job (``symsvg``), so this tool has to start the CLI. The
    binary is taken from ``KICAD_CLI`` when set, otherwise from ``PATH``.
    """
    executable = os.environ.get(CLI_VARIABLE) or CLI_NAME
    found = shutil.which(executable)

    if found is None:
        raise ToolError(
            f"{executable} was not found; set {CLI_VARIABLE} to the KiCad nightly's "
            "kicad-cli (the symbol SVG export is only available on the command line)",
            status=Status.KICAD_UNAVAILABLE,
        )

    return found


def _lib_id(kicad: KiCad, lib_id: str | None, result: ToolResult) -> LibraryId:
    """Return the requested symbol, or the one open in the symbol editor."""
    requested = requested_library_id(lib_id)

    if requested is not None:
        return requested

    document = open_document(
        kicad,
        find_symbol_document,
        None,
        noun="symbol",
        unavailable_status=Status.SYMBOL_UNAVAILABLE,
    )
    result.connected = True
    result.body["document"] = document_to_dict(document)

    opened = LibraryId.from_document(document)

    if opened is None:
        raise ToolError(
            "the open symbol document carries no library id",
            status=Status.INVALID_REQUEST,
        )

    return opened


def _command(
    executable: str,
    entry_name: str,
    destination: Path,
    library_file: Path,
    theme: str | None,
    black_and_white: bool,
    include_hidden_pins: bool,
    include_hidden_fields: bool,
) -> list[str]:
    command = [
        executable,
        "sym",
        "export",
        "svg",
        "-s",
        entry_name,
        "-o",
        str(destination),
    ]

    if theme is not None:
        command.extend(["-t", theme])

    if black_and_white:
        command.append("--black-and-white")

    if include_hidden_pins:
        command.append("--include-hidden-pins")

    if include_hidden_fields:
        command.append("--include-hidden-fields")

    command.append(str(library_file))

    return command


def _written(destination: Path, entry_name: str) -> list[str]:
    """Return the SVGs the CLI writes for one symbol, named ``<symbol>_unitN.svg``."""
    prefix = f"{entry_name}_unit"

    return [
        str(path)
        for path in sorted(destination.iterdir())
        if path.suffix == ".svg" and path.name.startswith(prefix)
    ]


@mcp.tool()
def export_symbol_svg(
    output_dir: str,
    lib_id: str | None = None,
    theme: str | None = None,
    black_and_white: bool = False,
    include_hidden_pins: bool = False,
    include_hidden_fields: bool = False,
) -> dict[str, Any]:
    """Plot a symbol to SVG files with ``kicad-cli sym export svg``.

    ``output_dir`` is the directory to write into, one ``<symbol>_unitN.svg`` per
    unit; a relative path is resolved from the library file's directory. ``lib_id``
    is ``Library:Name`` and defaults to the symbol open in the symbol editor; the
    library is found through the ``sym-lib-table`` files under KiCad's
    configuration directory, so KiCad does not have to be running.

    ``theme`` selects a color theme (KiCad's symbol editor theme when omitted),
    ``black_and_white`` drops all colors, and ``include_hidden_pins`` and
    ``include_hidden_fields`` plot the hidden pins and fields that the editor
    leaves out.

    KiCad 11 has no IPC command for plotting a symbol, so this wraps the CLI.
    The CLI reads the library file from disk: unsaved edits in the symbol editor
    are not included. The result reports the resolved library, the command and
    its exit code, and the files written.
    """
    result = ToolResult(
        body={
            "symbol": None,
            "document": None,
            "library": None,
            "output_dir": output_dir,
            "command": [],
            "exit_code": None,
            "output_paths": [],
            "stdout": "",
            "stderr": "",
        }
    )

    def export(kicad: KiCad) -> None:
        target = _lib_id(kicad, lib_id, result)
        result.body["symbol"] = str(target)

        location = tables.resolve(
            LibraryKind.SYMBOL, target.library_nickname, target.entry_name
        )
        library_file = Path(location.uri)
        result.body["library"] = {
            "nickname": location.nickname,
            "table": str(location.table),
            "file": str(library_file),
        }

        destination = Path(os.path.expanduser(output_dir))

        if not destination.is_absolute():
            destination = library_file.parent / destination

        destination.mkdir(parents=True, exist_ok=True)
        result.body["output_dir"] = str(destination)

        command = _command(
            _cli(),
            target.entry_name,
            destination,
            library_file,
            theme,
            black_and_white,
            include_hidden_pins,
            include_hidden_fields,
        )
        result.body["command"] = command

        completed = subprocess.run(
            command,
            capture_output=True,
            check=False,
            text=True,
            timeout=CLI_TIMEOUT_S,
        )
        result.body["exit_code"] = completed.returncode
        result.body["stdout"] = completed.stdout
        result.body["stderr"] = completed.stderr
        result.body["output_paths"] = _written(destination, target.entry_name)

        if completed.returncode != 0:
            message = (completed.stderr or completed.stdout).strip()

            raise ToolError(
                f"kicad-cli sym export svg failed: {message or 'no output'}",
                status=Status.KICAD_ERROR,
            )

    return run_tool(result, export)
