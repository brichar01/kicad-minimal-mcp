"""Integration tests for the symbol SVG export, through the MCP boundary."""

from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

SYMBOL_LIB = """(kicad_symbol_lib
\t(version 20261106)
\t(generator "kicad_symbol_editor")
\t(generator_version "10.99")
\t(symbol "PART"
\t\t(exclude_from_sim no)
\t\t(in_bom yes)
\t\t(on_board yes)
\t\t(symbol "PART_0_0")
\t)
)
"""

FAKE_CLI = """#!/usr/bin/env python3
import sys
from pathlib import Path

arguments = sys.argv[1:]
destination = Path(arguments[arguments.index("-o") + 1])
name = arguments[arguments.index("-s") + 1]
target = destination / (name + "_unit1.svg")
target.write_text("<svg/>", encoding="utf-8")
print("Plotting symbol %r unit 1 to %r" % (name, str(target)))
"""


@pytest.fixture
def house(tmp_path: Path) -> tuple[Path, Path]:
    """A configuration root with one symbol library holding ``house:PART``."""
    config = tmp_path / "config"
    tables = config / "10.0"
    tables.mkdir(parents=True)

    symbol_lib = tmp_path / "house.kicad_sym"
    symbol_lib.write_text(SYMBOL_LIB, encoding="utf-8")

    (tables / "sym-lib-table").write_text(
        "(sym_lib_table\n"
        "\t(version 7)\n"
        f'\t(lib (name "house") (type "KiCad") (uri "{symbol_lib}"))\n'
        ")\n",
        encoding="utf-8",
    )

    return config, symbol_lib


@pytest.fixture
def fake_cli(tmp_path: Path) -> Path:
    """A stand-in ``kicad-cli`` that writes the SVG the real one would."""
    script = tmp_path / "kicad-cli"
    script.write_text(FAKE_CLI, encoding="utf-8")
    script.chmod(0o755)

    return script


async def test_export_symbol_svg_writes_the_svg(mcp_no_kicad, house, fake_cli) -> None:
    config, symbol_lib = house

    async with mcp_no_kicad(
        env={"KICAD_CONFIG_HOME": str(config), "KICAD_CLI": str(fake_cli)}
    ) as server:
        result = await server.call_tool(
            "export_symbol_svg",
            {
                "lib_id": "house:PART",
                "output_dir": "svg",
                "theme": "KiCad Default",
                "black_and_white": True,
                "include_hidden_pins": True,
            },
        )

    assert result["ok"] is True
    assert result["symbol"] == "house:PART"
    assert result["document"] is None
    assert result["library"]["nickname"] == "house"
    assert result["library"]["file"] == str(symbol_lib)
    assert result["output_dir"] == str(symbol_lib.parent / "svg")
    assert result["output_paths"] == [str(symbol_lib.parent / "svg" / "PART_unit1.svg")]
    assert Path(result["output_paths"][0]).is_file()

    command = result["command"]
    assert command[1:5] == ["sym", "export", "svg", "-s"]
    assert command[5] == "PART"
    assert command[-1] == str(symbol_lib)
    assert "-t" in command
    assert "--black-and-white" in command
    assert "--include-hidden-pins" in command
    assert "--include-hidden-fields" not in command


async def test_export_symbol_svg_reports_a_failing_cli(
    mcp_no_kicad, house, tmp_path
) -> None:
    config, _ = house
    script = tmp_path / "kicad-cli"
    script.write_text("#!/bin/sh\necho 'boom' >&2\nexit 2\n", encoding="utf-8")
    script.chmod(0o755)

    async with mcp_no_kicad(
        env={"KICAD_CONFIG_HOME": str(config), "KICAD_CLI": str(script)}
    ) as server:
        result = await server.call_tool(
            "export_symbol_svg", {"lib_id": "house:PART", "output_dir": "svg"}
        )

    assert result["ok"] is False
    assert result["status"] == "kicad_error"
    assert result["retryable"] is False
    assert result["exit_code"] == 2
    assert "boom" in result["error"]


async def test_export_symbol_svg_reports_a_missing_cli(
    mcp_no_kicad, house, tmp_path
) -> None:
    config, _ = house

    async with mcp_no_kicad(
        env={
            "KICAD_CONFIG_HOME": str(config),
            "KICAD_CLI": str(tmp_path / "absent" / "kicad-cli"),
        }
    ) as server:
        result = await server.call_tool(
            "export_symbol_svg", {"lib_id": "house:PART", "output_dir": "svg"}
        )

    assert result["ok"] is False
    assert result["status"] == "kicad_unavailable"
    assert result["retryable"] is False
    assert "KICAD_CLI" in result["error"]
