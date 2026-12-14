"""Locating a library file and writing it safely.

The IPC API has no command that reports where a library lives, so the nickname
in a ``Library:Name`` reference is resolved through the ``sym-lib-table`` and
``fp-lib-table`` files KiCad keeps in its configuration directory. Writes go
through a temporary file in the same directory and replace the target, so an
interrupted tool call cannot leave a truncated library behind.
"""

from __future__ import annotations

import os
import re
import tempfile
import time
from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from kipy import KiCad
from kipy.errors import ConnectionError, LibraryCommandError
from kipy.proto.common.types.library_types_pb2 import (
    LibraryLoadStatus,
    LibraryTableScope,
    LibraryType,
)

from kicad_minimal_mcp.library import sexpr

CONFIG_HOME_VARIABLE = "KICAD_CONFIG_HOME"
"""KiCad's own override for the configuration root; set it to test resolution."""

UNRESOLVED_VARIABLE = re.compile(r"\$(?:\{(\w+)\}|(\w+))")

TABLE_NAMES = {"symbol": "sym-lib-table", "footprint": "fp-lib-table"}

RELOAD_TIMEOUT_S = 5.0
"""How long to wait for KiCad to finish rereading a library file."""
POLL_INTERVAL_S = 0.1


@dataclass(frozen=True)
class Reload:
    """The outcome of asking a running KiCad to reread a library."""

    reached: bool
    """KiCad answered the request."""

    loaded: bool
    """The library finished loading without an error."""

    error: str | None = None


class LibraryKind(StrEnum):
    FOOTPRINT = "footprint"
    SYMBOL = "symbol"


@dataclass(frozen=True)
class LibraryLocation:
    """A resolved library: the nickname, the table row, and the path it names."""

    kind: LibraryKind
    nickname: str
    entry_name: str
    uri: str
    table: Path

    @property
    def path(self) -> Path:
        """The file this library entry lives in."""
        if self.kind is LibraryKind.SYMBOL:
            return Path(self.uri)

        return Path(self.uri) / f"{self.entry_name}.kicad_mod"


def _config_roots() -> list[Path]:
    override = os.environ.get(CONFIG_HOME_VARIABLE)

    if override:
        return [Path(override)]

    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg) if xdg else Path.home() / ".config"

    return [base / "kicad"]


def _version_key(path: Path) -> tuple[int, ...]:
    """Order KiCad's version directories so the newest table is read first."""
    parts: list[int] = []

    for part in path.parent.name.split("."):
        if not part.isdigit():
            return ()

        parts.append(int(part))

    return tuple(parts)


def table_files(kind: LibraryKind, roots: Iterable[Path]) -> list[Path]:
    """Return the candidate table files, newest version first."""
    name = TABLE_NAMES[kind]
    found: list[Path] = []

    for root in roots:
        if root.is_file():
            found.append(root)
            continue

        direct = root / name

        if direct.is_file():
            found.append(direct)

        found.extend(sorted(root.glob(f"*/{name}"), key=_version_key, reverse=True))

    return found


def _expand(uri: str, table: Path) -> str:
    """Expand environment variables and ``~`` the way KiCad does."""
    expanded = os.path.expandvars(uri)
    remaining = UNRESOLVED_VARIABLE.search(expanded)

    if remaining:
        variable = remaining.group(1) or remaining.group(2)
        raise ValueError(
            f"library table {table} uses ${variable}, which is not set in the MCP "
            "environment; use an absolute path in the table or export the variable"
        )

    return os.path.expanduser(expanded)


def _row_value(text: str, row: sexpr.Span, name: str) -> str | None:
    form = sexpr.find_list(text, row, name)

    if form is None:
        return None

    values = sexpr.string_values(text, form)

    return values[0] if values else None


def read_table(path: Path, kind: LibraryKind) -> dict[str, str]:
    """Return the ``name -> uri`` rows of one table, keeping only file libraries."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ValueError(
            f"could not read library table {path}: {exc.strerror}"
        ) from exc

    if sexpr.head(text, sexpr.root(text)) != TABLE_NAMES[kind].replace("-", "_"):
        raise ValueError(f"{path} is not a {TABLE_NAMES[kind]} file")

    rows: dict[str, str] = {}
    root = sexpr.root(text)

    for child in sexpr.child_lists(text, root):
        if sexpr.head(text, child.span) != "lib":
            continue

        nickname = _row_value(text, child.span, "name")
        library_type = _row_value(text, child.span, "type") or "KiCad"

        if not nickname:
            continue

        if library_type != "KiCad":
            rows.setdefault(nickname, "")
            continue

        uri = _row_value(text, child.span, "uri")

        if uri:
            rows[nickname] = uri

    return rows


def resolve(
    kind: LibraryKind,
    nickname: str,
    entry_name: str,
    roots: Iterable[Path] | None = None,
) -> LibraryLocation:
    """Find the file a ``Library:Name`` reference names.

    Every table under the configuration root is searched, newest version first,
    so the same call works against a stable and a nightly installation.
    """
    searched: list[Path] = []

    for table in table_files(kind, _config_roots() if roots is None else roots):
        searched.append(table)

        for row_nickname, uri in read_table(table, kind).items():
            if row_nickname != nickname:
                continue

            if not uri:
                raise ValueError(
                    f"library {nickname!r} in {table} is not a file library; these "
                    "tools only write KiCad-format libraries"
                )

            location = LibraryLocation(
                kind=kind,
                nickname=nickname,
                entry_name=entry_name,
                uri=_expand(uri, table),
                table=table,
            )
            _check_target(location)

            return location

    places = ", ".join(str(path) for path in searched) or "none found"

    raise ValueError(
        f"no {kind} library named {nickname!r} in the library tables searched ({places})"
    )


def _check_target(location: LibraryLocation) -> None:
    """Reject a row this writer cannot safely edit."""
    path = Path(location.uri)

    if location.kind is LibraryKind.SYMBOL:
        if path.suffix != ".kicad_sym":
            raise ValueError(
                f"library {location.nickname!r} names {path}, which is not a .kicad_sym file"
            )

        if not path.is_file():
            raise ValueError(f"symbol library file {path} does not exist")

        return

    if path.suffix == ".kicad_mod":
        raise ValueError(
            f"library {location.nickname!r} names the footprint file {path}, not a "
            ".pretty directory; one footprint per file is the only supported layout"
        )

    if not path.is_dir():
        raise ValueError(f"footprint library directory {path} does not exist")


def write_text(path: Path, text: str) -> None:
    """Replace ``path`` with ``text`` in one step, keeping its permissions."""
    handle, temporary = tempfile.mkstemp(
        dir=path.parent, prefix=f".{path.name}.", suffix=".tmp"
    )

    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())

        os.chmod(temporary, path.stat().st_mode)
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def reload_library(kicad: KiCad, kind: LibraryKind, nickname: str) -> Reload:
    """Ask a running KiCad to reread the library and wait until it has.

    A reload is a convenience, not part of the write: the file is already on
    disk when this is called, so a missing KiCad or a table row KiCad does not
    know is reported rather than raised.
    """
    library_type = (
        LibraryType.LT_SYMBOL
        if kind is LibraryKind.SYMBOL
        else LibraryType.LT_FOOTPRINT
    )

    try:
        kicad.reload_library(library_type, LibraryTableScope.LTS_GLOBAL, [nickname])
    except ConnectionError:
        return Reload(reached=False, loaded=False)
    except LibraryCommandError as exc:
        return Reload(reached=True, loaded=False, error=str(exc))

    deadline = time.monotonic() + RELOAD_TIMEOUT_S

    while True:
        try:
            statuses = kicad.get_library_statuses(
                [library_type], LibraryTableScope.LTS_GLOBAL
            )
        except (ConnectionError, LibraryCommandError):
            return Reload(reached=False, loaded=False)

        entry = next((item for item in statuses if item.nickname == nickname), None)

        if entry is None:
            return Reload(
                reached=True,
                loaded=False,
                error=f"KiCad does not list {nickname!r} in its global library table",
            )

        if entry.status != LibraryLoadStatus.LLS_LOADING:
            return Reload(
                reached=True,
                loaded=entry.error_message is None,
                error=entry.error_message,
            )

        if time.monotonic() >= deadline:
            return Reload(
                reached=True,
                loaded=False,
                error=(
                    f"KiCad did not finish loading {nickname!r} within "
                    f"{RELOAD_TIMEOUT_S:g} s"
                ),
            )

        time.sleep(POLL_INTERVAL_S)
