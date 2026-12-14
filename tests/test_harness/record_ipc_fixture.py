"""Record raw KiCad IPC request/response exchanges into a binary fixture.

The integration tests use this script to capture what the MCP tools send to a
real KiCad instance.  The fake test transport replays the recorded replies over
an ``ipc://`` socket without needing KiCad running.

Usage::

    # Point at a running KiCad GUI (or a headless api-server) with the
    # footprint editor open, then record a read-only call:
    uv run python tests/test_harness/record_ipc_fixture.py \
        --socket /tmp/kicad/api.sock \
        footprint-items tests/test_harness/ipc_recordings/footprint_items_all.bin

    # The socket is auto-detected when --socket/KICAD_API_SOCKET is not set.
    uv run python tests/test_harness/record_ipc_fixture.py \
        open-documents tests/test_harness/ipc_recordings/open_documents_footprint.bin \
        --document-type footprint

    # Record a schematic read with the schematic editor open.  The MCP server
    # has no schematic tools yet, so the ``schematic-*`` scenarios call kipy
    # directly and record what the equivalent tools will send:
    uv run python tests/test_harness/record_ipc_fixture.py \
        schematic-symbols tests/test_harness/ipc_recordings/schematic_items_symbols.bin

    # Schematic read by ID takes one or more --item-id values, and the export
    # scenarios need an output path:
    uv run python tests/test_harness/record_ipc_fixture.py \
        schematic-items-by-id tests/test_harness/ipc_recordings/schematic_items_by_id.bin \
        --item-id 0b4cfc72-c6ba-41bc-a8de-6b69c8bc6772
    uv run python tests/test_harness/record_ipc_fixture.py \
        schematic-export-pdf tests/test_harness/ipc_recordings/schematic_export_pdf.bin \
        --export-path /tmp/kicad/fixtures/schematic.pdf

Fixture format (little-endian)::

    magic      8 bytes   b"KCMIPCF1"
    count      u32       number of request/response exchanges
    repeated count times:
        req_len   u32
        request   req_len bytes   raw serialized ApiRequest
        rsp_len   u32
        response  rsp_len bytes   raw serialized ApiResponse

Each exchange is exactly what kipy's transport sends and receives, so a fake
server can return ``response`` byte-for-byte after reading the corresponding
``request``.  The request is retained so tests can also assert that the MCP
functions generated the expected IPC command.
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import struct
import sys
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from kipy.client import KiCadClient
from kipy.geometry import Vector2
from kipy.proto.common.types import KIID
from kipy.schematic import Schematic
from kipy.schematic_jobs import BOMFieldSettings
from kipy.schematic_types import SchematicText

from kicad_minimal_mcp.connection import kicad_client
from kicad_minimal_mcp.documents import find_footprint_document, find_symbol_document
from kicad_minimal_mcp.footprint.editor import footprint_editor
from kicad_minimal_mcp.identifiers import LibraryId
from kicad_minimal_mcp.server import (
    delete_footprint_items,
    delete_symbol_items,
    get_footprint_items,
    get_open_documents,
    get_symbol_items,
    kicad_status,
    save_footprint_as,
    write_footprint_items,
    write_schematic_items,
    write_symbol_items,
)
from kicad_minimal_mcp.symbol.editor import symbol_editor

MAGIC = b"KCMIPCF1"
_U32 = struct.Struct("<I")


@dataclass(frozen=True)
class Exchange:
    """One raw IPC round trip."""

    request: bytes
    response: bytes


def write_recording(path: Path, exchanges: list[Exchange]) -> None:
    """Write exchanges to ``path`` atomically."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f"{path.name}.tmp")

    with temporary.open("wb") as fixture:
        fixture.write(MAGIC)
        fixture.write(_U32.pack(len(exchanges)))
        for exchange in exchanges:
            fixture.write(_U32.pack(len(exchange.request)))
            fixture.write(exchange.request)
            fixture.write(_U32.pack(len(exchange.response)))
            fixture.write(exchange.response)

    temporary.replace(path)


def read_recording(path: Path) -> list[Exchange]:
    """Read a fixture written by :func:`write_recording`."""
    with path.open("rb") as fixture:
        if fixture.read(len(MAGIC)) != MAGIC:
            raise ValueError(f"{path} is not a KiCad IPC fixture")

        (count,) = _U32.unpack(_read_exact(fixture, _U32.size, path))
        exchanges = []
        for _ in range(count):
            (request_length,) = _U32.unpack(_read_exact(fixture, _U32.size, path))
            request = _read_exact(fixture, request_length, path)
            (response_length,) = _U32.unpack(_read_exact(fixture, _U32.size, path))
            response = _read_exact(fixture, response_length, path)
            exchanges.append(Exchange(request=request, response=response))

        if fixture.read(1):
            raise ValueError(f"{path} has trailing data after the last exchange")

    return exchanges


def _read_exact(fixture: Any, size: int, path: Path) -> bytes:
    data = fixture.read(size)
    if len(data) != size:
        raise ValueError(f"{path} is truncated")
    return data


class _RecordingConnection:
    """Wrap a pynng request socket and capture each raw round trip."""

    def __init__(self, connection: Any, exchanges: list[Exchange]) -> None:
        self._connection = connection
        self._exchanges = exchanges
        self._pending_request: bytes | None = None

    def send(self, data: Any, *args: Any, **kwargs: Any) -> Any:
        result = self._connection.send(data, *args, **kwargs)
        self._pending_request = bytes(data)
        return result

    def recv_msg(self) -> Any:
        message = self._connection.recv_msg()
        if self._pending_request is None:
            raise RuntimeError("received an IPC reply without a recorded request")
        self._exchanges.append(
            Exchange(
                request=self._pending_request,
                response=bytes(message.bytes),
            )
        )
        self._pending_request = None
        return message

    def __getattr__(self, name: str) -> Any:
        return getattr(self._connection, name)


@contextmanager
def record_exchanges() -> Iterator[list[Exchange]]:
    """Capture raw traffic for every KiCad client created in the block.

    ``KiCadClient`` connects lazily, so patching its ``_connect`` method is
    enough to wrap the underlying pynng socket for any ``KiCad()`` instance the
    MCP tool creates.
    """
    exchanges: list[Exchange] = []
    original_connect = KiCadClient._connect

    def recording_connect(client: KiCadClient) -> None:
        original_connect(client)
        client._conn = _RecordingConnection(  # pyright: ignore[reportAttributeAccessIssue]
            client._conn, exchanges
        )

    KiCadClient._connect = recording_connect  # type: ignore[method-assign]
    try:
        yield exchanges
    finally:
        KiCadClient._connect = original_connect  # type: ignore[method-assign]


def run_scenario(
    scenario: str,
    *,
    document_type: str,
    lib_id: str | None,
    item_type: str,
    item_ids: list[str],
    items: list[dict[str, Any]],
    save: bool,
    export_path: str | None,
    target: str | None,
) -> dict[str, Any]:
    """Invoke one MCP tool and return its result."""
    if scenario in SCHEMATIC_SCENARIOS:
        return run_schematic_scenario(
            scenario,
            lib_id=lib_id,
            item_ids=item_ids,
            export_path=export_path,
        )
    if scenario == "schematic-write-items":
        return write_schematic_items(items=items, save=save)
    if scenario == "status":
        return kicad_status()
    if scenario == "open-documents":
        return get_open_documents(document_type)
    if scenario == "footprint-items":
        return get_footprint_items(lib_id=lib_id, item_type=item_type)
    if scenario == "footprint-items-by-id":
        return get_footprint_items(
            lib_id=lib_id,
            item_type=item_type,
            item_ids=item_ids,
        )
    if scenario == "write-footprint-items":
        return write_footprint_items(items=items, lib_id=lib_id, save=save)
    if scenario == "delete-footprint-items":
        return delete_footprint_items(item_ids=item_ids, lib_id=lib_id, save=save)
    if scenario == "save-footprint-as":
        library, name = parse_save_target(target)
        return save_footprint_as(library=library, name=name, lib_id=lib_id)
    if scenario == "symbol-items":
        return get_symbol_items(
            lib_id=lib_id,
            item_type=item_type,
            item_ids=item_ids or None,
        )
    if scenario == "write-symbol-items":
        return write_symbol_items(items=items, lib_id=lib_id, save=save)
    if scenario == "delete-symbol-items":
        return delete_symbol_items(item_ids=item_ids, lib_id=lib_id, save=save)
    raise ValueError(f"unknown scenario {scenario!r}")


def _revert(scenario: str, lib_id: str | None) -> None:
    """Discard unsaved recording edits and restore the open document."""
    if scenario.startswith("schematic"):
        kicad_client().get_schematic().revert()
        return

    kicad = kicad_client()
    library_id = LibraryId.parse(lib_id) if lib_id is not None else None

    if scenario.startswith("symbol"):
        document = find_symbol_document(kicad, library_id)
        editor = symbol_editor(kicad, document)
    else:
        document = find_footprint_document(kicad, library_id)
        editor = footprint_editor(kicad, document)

    editor.revert()


SCHEMATIC_SCENARIOS = frozenset(
    {
        "schematic-items",
        "schematic-items-by-id",
        "schematic-lines",
        "schematic-text",
        "schematic-labels",
        "schematic-symbols",
        "schematic-sheet-symbols",
        "schematic-hierarchy",
        "schematic-export-pdf",
        "schematic-export-bom",
        "schematic-create-items",
        "schematic-update-items",
        "schematic-delete-items",
        "schematic-commit-push",
        "schematic-commit-drop",
        "schematic-save",
        "schematic-revert",
        "schematic-place-symbol",
    }
)
"""Scenarios recorded through kipy rather than through an MCP tool."""

SCHEMATIC_TOOL_SCENARIOS = frozenset({"schematic-write-items"})
"""Schematic scenarios recorded at the MCP tool boundary."""


def parse_save_target(target: str | None) -> tuple[str, str]:
    """Split the ``--target Library:Name`` of the save-footprint-as scenario."""
    if target is None:
        raise ValueError("--target Library:Name is required for save-footprint-as")

    library_id = LibraryId.parse(target)
    return library_id.library_nickname, library_id.entry_name


BOM_PRESET_GROUPED = "Grouped By Value"
"""KiCad's built-in BOM preset that groups symbols by value."""

FIXTURE_TEXT = "IPC fixture created text"
"""Value of the note the schematic write scenarios create."""

UPDATED_FIXTURE_TEXT = "IPC fixture updated text"
"""Value applied to that note when it is updated."""

FIXTURE_POSITION_MM = (60.0, 60.0)
"""Where the write scenarios place the note, in millimetres."""

UPDATED_POSITION_MM = (62.0, 64.0)
"""Where the update scenarios move the note to, in millimetres."""

PLACE_POSITION_MM = (50.0, 50.0)
"""Where schematic-place-symbol drops the library symbol, in millimetres."""

FIXTURE_COMMIT_MESSAGE = "IPC fixture commit"
"""Undo-history message attached to a pushed schematic commit."""


def _fixture_text() -> SchematicText:
    """Return the note used as the subject of the schematic write scenarios."""
    text = SchematicText()
    text.value = FIXTURE_TEXT
    text.position = Vector2.from_xy_mm(*FIXTURE_POSITION_MM)
    text.text.attributes.size = Vector2.from_xy_mm(1.5, 1.5)
    return text


def _fixture_text_by_id(schematic: Schematic, item_ids: list[str]) -> SchematicText:
    """Return the single text item named by ``item_ids``."""
    if not item_ids:
        raise ValueError(
            "this scenario requires the --item-id of an existing text item"
        )

    items = schematic.get_items_by_id([KIID(value=item_id) for item_id in item_ids])
    if len(items) != 1 or not isinstance(items[0], SchematicText):
        raise ValueError("--item-id must name exactly one existing text item")

    return items[0]


def _describe_items(items: Iterable[Any]) -> dict[str, Any]:
    """Summarise the items returned by a schematic read call."""
    described = list(items)
    return {
        "item_count": len(described),
        "item_types": sorted({type(item).__name__ for item in described}),
        "item_ids": [item.id.value for item in described],
    }


def run_schematic_scenario(
    scenario: str,
    *,
    lib_id: str | None,
    item_ids: list[str],
    export_path: str | None,
) -> dict[str, Any]:
    """Invoke a schematic call through kipy and return a summary of the result.

    These scenarios exist because the MCP server has no schematic tools yet.
    They record the open-document lookup that finds the schematic, followed by
    the read, write, or export command, so the fixtures can be replayed against
    the schematic tools once those tools exist.

    The write scenarios share one note item: ``schematic-create-items`` makes
    it, ``schematic-update-items``, ``schematic-commit-push`` and
    ``schematic-delete-items`` take its ID from ``--item-id``, and reverting the
    document afterwards discards all of them.
    """
    kicad = kicad_client()
    schematic = kicad.get_schematic()

    if scenario == "schematic-items":
        return _describe_items(schematic.get_items())
    if scenario == "schematic-items-by-id":
        if not item_ids:
            raise ValueError("schematic-items-by-id requires at least one --item-id")
        return _describe_items(
            schematic.get_items_by_id([KIID(value=item_id) for item_id in item_ids])
        )
    if scenario == "schematic-lines":
        return _describe_items(schematic.get_lines())
    if scenario == "schematic-text":
        return _describe_items(schematic.get_text())
    if scenario == "schematic-labels":
        return _describe_items(schematic.get_labels())
    if scenario == "schematic-symbols":
        return _describe_items(schematic.get_symbols())
    if scenario == "schematic-sheet-symbols":
        return _describe_items(schematic.get_sheet_symbols())
    if scenario == "schematic-hierarchy":
        hierarchy = schematic.get_hierarchy()
        return {
            "root": hierarchy.root.name,
            "sheets": [
                {"name": sheet.name, "page_number": sheet.page_number}
                for sheet in hierarchy
            ],
        }

    if scenario == "schematic-create-items":
        commit = schematic.begin_commit()
        schematic.create_items(_fixture_text())
        schematic.push_commit(commit)
        return _describe_items(schematic.get_text())
    if scenario == "schematic-update-items":
        text = _fixture_text_by_id(schematic, item_ids)
        text.value = UPDATED_FIXTURE_TEXT
        text.position = Vector2.from_xy_mm(*UPDATED_POSITION_MM)
        commit = schematic.begin_commit()
        schematic.update_items(text)
        schematic.push_commit(commit)
        return _describe_items(schematic.get_text())
    if scenario == "schematic-delete-items":
        if not item_ids:
            raise ValueError("schematic-delete-items requires at least one --item-id")
        commit = schematic.begin_commit()
        schematic.remove_items_by_id([KIID(value=item_id) for item_id in item_ids])
        schematic.push_commit(commit)
        # A delete reports the whole document afterwards, because the caller
        # cannot know the deleted items' types without reading them first.
        return _describe_items(schematic.get_items())
    if scenario == "schematic-commit-push":
        text = _fixture_text_by_id(schematic, item_ids)
        commit = schematic.begin_commit()
        text.value = UPDATED_FIXTURE_TEXT
        schematic.update_items(text)
        text.position = Vector2.from_xy_mm(*UPDATED_POSITION_MM)
        schematic.update_items(text)
        schematic.push_commit(commit, message=FIXTURE_COMMIT_MESSAGE)
        return _describe_items(schematic.get_text())
    if scenario == "schematic-commit-drop":
        commit = schematic.begin_commit()
        schematic.create_items(_fixture_text())
        schematic.drop_commit(commit)
        return _describe_items(schematic.get_text())
    if scenario == "schematic-save":
        schematic.save()
        return {"saved": True}
    if scenario == "schematic-revert":
        schematic.revert()
        return {"reverted": True}
    if scenario == "schematic-place-symbol":
        if lib_id is None:
            raise ValueError("schematic-place-symbol requires --lib-id")
        symbol = schematic.place_symbol_from_library(
            lib_id,
            Vector2.from_xy_mm(*PLACE_POSITION_MM),
        )
        return {
            "reference": symbol.reference,
            "value": symbol.value,
            "item_id": symbol.id.value,
        }

    if export_path is None:
        raise ValueError(f"{scenario} requires --export-path")

    if scenario == "schematic-export-pdf":
        job = schematic.export_pdf(export_path)
    else:
        field_settings = BOMFieldSettings()
        field_settings.preset_name = BOM_PRESET_GROUPED
        job = schematic.export_bom(export_path, field_settings=field_settings)

    return {
        "status": job.status,
        "output_paths": job.output_paths,
        "message": job.message,
    }


def _candidate_sockets() -> list[Path]:
    candidates: list[Path] = []

    configured = os.environ.get("KICAD_API_SOCKET")
    if configured:
        candidates.append(Path(configured.removeprefix("ipc://")))

    candidates.append(Path("/tmp/kicad/api.sock"))

    runtime_dir = os.environ.get("XDG_RUNTIME_DIR")
    if runtime_dir:
        candidates.append(Path(runtime_dir) / "kicad" / "api.sock")

    for pattern in (
        "/tmp/nix-shell.*/kicad/api.sock",
        "/proc/[0-9]*/root/tmp/nix-shell.*/kicad/api.sock",
        "/proc/[0-9]*/root/tmp/kicad/api.sock",
    ):
        candidates.extend(Path(path) for path in glob.glob(pattern))

    unique: list[Path] = []
    seen: set[Path] = set()
    for candidate in candidates:
        if candidate in seen:
            continue
        seen.add(candidate)
        if candidate.is_socket():
            unique.append(candidate)

    # Prefer the most recently created/updated socket, which is normally the
    # live KiCad instance rather than a leftover from a previous run.
    unique.sort(key=lambda path: path.stat().st_mtime_ns, reverse=True)
    return unique


def _socket_is_live(socket_path: Path) -> bool:
    previous = os.environ.get("KICAD_API_SOCKET")
    os.environ["KICAD_API_SOCKET"] = f"ipc://{socket_path}"
    try:
        kicad_client().get_version()
        return True
    except Exception:  # noqa: BLE001 - probing an arbitrary socket
        return False
    finally:
        if previous is None:
            os.environ.pop("KICAD_API_SOCKET", None)
        else:
            os.environ["KICAD_API_SOCKET"] = previous


def _select_socket(explicit: str | None) -> None:
    """Set KICAD_API_SOCKET to an explicit or auto-detected live socket."""
    if explicit:
        path = Path(explicit.removeprefix("ipc://"))
        os.environ["KICAD_API_SOCKET"] = f"ipc://{path}"
        return

    if os.environ.get("KICAD_API_SOCKET"):
        return

    for candidate in _candidate_sockets():
        if _socket_is_live(candidate):
            os.environ["KICAD_API_SOCKET"] = f"ipc://{candidate}"
            return

    raise SystemExit(
        "no live KiCad IPC server found; set KICAD_API_SOCKET or pass --socket"
    )


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "scenario",
        choices=(
            "status",
            "open-documents",
            "footprint-items",
            "footprint-items-by-id",
            "write-footprint-items",
            "delete-footprint-items",
            "save-footprint-as",
            "symbol-items",
            "write-symbol-items",
            "delete-symbol-items",
            *sorted(SCHEMATIC_SCENARIOS | SCHEMATIC_TOOL_SCENARIOS),
        ),
    )
    parser.add_argument("output", type=Path)
    parser.add_argument(
        "--socket",
        help="KiCad IPC socket path (defaults to KICAD_API_SOCKET or auto-detect)",
    )
    parser.add_argument(
        "--document-type",
        default="all",
        help="document type for open-documents (default: all)",
    )
    parser.add_argument(
        "--lib-id",
        default=None,
        help="footprint or symbol library ID for the item scenarios, or the"
        " symbol to place for schematic-place-symbol (default: the open one)",
    )
    parser.add_argument(
        "--item-type",
        default="all",
        help="item type filter for the item scenarios (default: all)",
    )
    parser.add_argument(
        "--item-id",
        action="append",
        default=[],
        help="item UUID to read or delete; may be repeated",
    )
    parser.add_argument(
        "--items-file",
        type=Path,
        help="JSON file containing item specifications for write-footprint-items",
    )
    parser.add_argument(
        "--target",
        default=None,
        help="destination Library:Name for the save-footprint-as scenario",
    )
    parser.add_argument(
        "--no-save",
        action="store_false",
        dest="save",
        help="leave the edited footprint unsaved",
    )
    parser.add_argument(
        "--export-path",
        default=None,
        help="output path for the schematic-export-* scenarios, as seen by KiCad",
    )
    parser.add_argument(
        "--revert",
        action="store_true",
        help="revert unsaved edits after recording a write scenario",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="overwrite an existing fixture",
    )
    parser.add_argument(
        "--print-result",
        action="store_true",
        help="print the full MCP tool result",
    )
    return parser.parse_args(argv)


def load_items(items_file: Path | None) -> list[dict[str, Any]]:
    """Return the item specifications stored in ``items_file``."""
    if items_file is None:
        return []

    with items_file.open(encoding="utf-8") as source:
        loaded = json.load(source)

    if isinstance(loaded, dict):
        return [loaded]
    if isinstance(loaded, list):
        return loaded

    raise ValueError("--items-file must contain an object or a list")


def record_scenario(
    scenario: str,
    *,
    document_type: str,
    lib_id: str | None,
    item_type: str,
    item_ids: list[str],
    items: list[dict[str, Any]],
    save: bool,
    export_path: str | None,
    target: str | None,
) -> tuple[list[Exchange], dict[str, Any]]:
    """Invoke one MCP tool and capture the IPC exchanges it produces."""
    with record_exchanges() as exchanges:
        result = run_scenario(
            scenario,
            document_type=document_type,
            lib_id=lib_id,
            item_type=item_type,
            item_ids=item_ids,
            items=items,
            save=save,
            export_path=export_path,
            target=target,
        )

    return list(exchanges), result


def main(
    scenario: str,
    output: Path,
    *,
    socket: str | None,
    document_type: str,
    lib_id: str | None,
    item_type: str,
    item_ids: list[str],
    items_file: Path | None,
    save: bool,
    export_path: str | None,
    target: str | None,
    revert: bool,
    force: bool,
    print_result: bool,
) -> int:
    """Record one scenario's raw IPC exchanges into ``output``."""
    if output.exists() and not force:
        print(
            f"error: {output} already exists; pass --force to overwrite",
            file=sys.stderr,
        )
        return 2

    try:
        items = load_items(items_file)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    _select_socket(socket)

    try:
        exchanges, result = record_scenario(
            scenario,
            document_type=document_type,
            lib_id=lib_id,
            item_type=item_type,
            item_ids=item_ids,
            items=items,
            save=save,
            export_path=export_path,
            target=target,
        )
    finally:
        if revert:
            _revert(scenario, lib_id)

    if not exchanges:
        print(
            "error: no IPC exchanges were recorded; the tool may have failed "
            "before connecting to KiCad",
            file=sys.stderr,
        )
        if result.get("error"):
            print(f"tool error: {result['error']}", file=sys.stderr)
        return 1

    write_recording(output, exchanges)

    print(f"recorded {len(exchanges)} IPC exchange(s) for {scenario!r} to {output}")
    if result.get("error") is not None:
        print(f"tool error: {result['error']}")
    if print_result:
        print(json.dumps(result, indent=2, sort_keys=True))

    return 0


if __name__ == "__main__":
    arguments = parse_args()
    raise SystemExit(
        main(
            arguments.scenario,
            arguments.output,
            socket=arguments.socket,
            document_type=arguments.document_type,
            lib_id=arguments.lib_id,
            item_type=arguments.item_type,
            item_ids=arguments.item_id,
            items_file=arguments.items_file,
            save=arguments.save,
            export_path=arguments.export_path,
            target=arguments.target,
            revert=arguments.revert,
            force=arguments.force,
            print_result=arguments.print_result,
        )
    )
