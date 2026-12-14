"""Integration tests for the library-file tools, through the MCP boundary."""

from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

SYMBOL_LIB = """(kicad_symbol_lib
\t(version 20261106)
\t(generator "kicad_symbol_editor")
\t(generator_version "10.99")
)
"""

FOOTPRINT = """(footprint "Test_Pad"
\t(version 20240108)
\t(generator "pcbnew")
\t(layer "F.Cu")
\t(pad "1" smd roundrect
\t\t(at 0 0)
\t\t(size 1 1)
\t\t(layers "F.Cu")
\t)
\t(embedded_fonts no)
)
"""


@pytest.fixture
def house(tmp_path: Path) -> tuple[Path, Path]:
    """A configuration root with one symbol and one footprint library."""
    config = tmp_path / "config"
    tables = config / "10.0"
    tables.mkdir(parents=True)

    symbol_lib = tmp_path / "house.kicad_sym"
    symbol_lib.write_text(SYMBOL_LIB, encoding="utf-8")
    pretty = tmp_path / "house.pretty"
    pretty.mkdir()
    (pretty / "Test_Pad.kicad_mod").write_text(FOOTPRINT, encoding="utf-8")

    (tables / "sym-lib-table").write_text(
        "(sym_lib_table\n"
        "\t(version 7)\n"
        f'\t(lib (name "house") (type "KiCad") (uri "{symbol_lib}"))\n'
        ")\n",
        encoding="utf-8",
    )
    (tables / "fp-lib-table").write_text(
        "(fp_lib_table\n"
        "\t(version 7)\n"
        f'\t(lib (name "house") (type "KiCad") (uri "{pretty}"))\n'
        ")\n",
        encoding="utf-8",
    )

    return config, symbol_lib


async def test_create_library_symbol_writes_the_entry(mcp_no_kicad, house) -> None:
    config, symbol_lib = house

    async with mcp_no_kicad(env={"KICAD_CONFIG_HOME": str(config)}) as server:
        result = await server.call_tool(
            "create_library_symbol",
            {
                "lib_id": "house:NEW",
                "value": "PN1",
                "footprint": "house:NEW_P",
                "datasheet": "https://example.invalid/pn1.pdf",
                "description": "Test part",
                "keywords": ["test", "part"],
                "footprint_filters": ["NEW_*"],
            },
        )

    assert result["ok"] is True
    assert result["status"] == "ok"
    assert result["created"] is True
    assert result["reloaded"] is False
    assert result["file"] == str(symbol_lib)
    assert result["library"]["nickname"] == "house"

    text = symbol_lib.read_text(encoding="utf-8")
    assert '(symbol "NEW"' in text
    assert '(property "Footprint" "house:NEW_P"' in text
    assert '(property "ki_keywords" "test part"' in text
    assert '(property "ki_fp_filters" "NEW_*"' in text
    assert text.startswith("(kicad_symbol_lib")


async def test_create_library_symbol_refuses_a_duplicate(mcp_no_kicad, house) -> None:
    config, _ = house

    async with mcp_no_kicad(env={"KICAD_CONFIG_HOME": str(config)}) as server:
        await server.call_tool(
            "create_library_symbol", {"lib_id": "house:NEW", "value": "PN1"}
        )
        result = await server.call_tool(
            "create_library_symbol", {"lib_id": "house:NEW", "value": "PN1"}
        )

    assert result["ok"] is False
    assert result["status"] == "invalid_request"
    assert result["retryable"] is False
    assert "already exists" in result["error"]


async def test_create_library_symbol_moves_a_field(mcp_no_kicad, house) -> None:
    config, symbol_lib = house

    async with mcp_no_kicad(env={"KICAD_CONFIG_HOME": str(config)}) as server:
        result = await server.call_tool(
            "create_library_symbol",
            {
                "lib_id": "house:NEW",
                "value": "PN1",
                "fields": [
                    {"name": "Reference", "at": {"x_mm": 0.0, "y_mm": 9.0}},
                    {"name": "MPN", "text": "PN1-TR", "visible": False},
                ],
            },
        )

    assert result["ok"] is True
    assert "MPN" in result["fields"]

    text = symbol_lib.read_text(encoding="utf-8")
    assert "(at 0 9 0)" in text
    assert '(property "MPN" "PN1-TR"' in text


async def test_footprint_models_round_trip(mcp_no_kicad, house) -> None:
    config, _ = house
    model = {
        "filename": "/tmp/part.step",
        "rotation": {"x": 0.0, "y": 0.0, "z": 90.0},
        "scale": {"x": 1.0, "y": 1.0, "z": 1.0},
        "offset": {"x": 0.5, "y": 0.0, "z": 0.0},
    }

    async with mcp_no_kicad(env={"KICAD_CONFIG_HOME": str(config)}) as server:
        written = await server.call_tool(
            "write_footprint_models", {"lib_id": "house:Test_Pad", "models": [model]}
        )
        read = await server.call_tool(
            "get_footprint_models", {"lib_id": "house:Test_Pad"}
        )

    assert written["ok"] is True
    assert written["written"] is True
    assert written["previous_count"] == 0
    assert written["count"] == 1
    assert written["missing_files"] == ["/tmp/part.step"]
    assert read["count"] == 1
    assert read["models"] == written["models"]


async def test_write_footprint_models_clears_the_list(mcp_no_kicad, house) -> None:
    config, _ = house
    model = {"filename": "/tmp/part.step"}

    async with mcp_no_kicad(env={"KICAD_CONFIG_HOME": str(config)}) as server:
        await server.call_tool(
            "write_footprint_models", {"lib_id": "house:Test_Pad", "models": [model]}
        )
        cleared = await server.call_tool(
            "write_footprint_models", {"lib_id": "house:Test_Pad", "models": []}
        )

    assert cleared["ok"] is True
    assert cleared["previous_count"] == 1
    assert cleared["count"] == 0


async def test_write_footprint_models_fills_an_omitted_axis(
    mcp_no_kicad, house
) -> None:
    config, _ = house

    async with mcp_no_kicad(env={"KICAD_CONFIG_HOME": str(config)}) as server:
        result = await server.call_tool(
            "write_footprint_models",
            {
                "lib_id": "house:Test_Pad",
                "models": [{"filename": "/tmp/a.step", "scale": {"x": 1, "z": 1}}],
            },
        )

    assert result["ok"] is True
    assert result["models"][0]["scale"] == {"x": 1.0, "y": 1.0, "z": 1.0}


async def test_footprint_models_round_trip_in_a_library_file(
    mcp_no_kicad, house
) -> None:
    from kicad_minimal_mcp.library import sexpr

    config, _ = house
    path = config.parent / "house.pretty" / "Test_Pad.kicad_mod"
    path.write_text(
        "(kicad_footprint_lib\n"
        "\t(version 20261031)\n"
        '\t(generator "kicad_footprint_editor")\n'
        '\t(generator_version "10.99")\n'
        + "\n".join("\t" + line for line in FOOTPRINT.splitlines())
        + "\n)\n",
        encoding="utf-8",
    )

    async with mcp_no_kicad(env={"KICAD_CONFIG_HOME": str(config)}) as server:
        written = await server.call_tool(
            "write_footprint_models",
            {"lib_id": "house:Test_Pad", "models": [{"filename": "/tmp/a.step"}]},
        )
        read = await server.call_tool(
            "get_footprint_models", {"lib_id": "house:Test_Pad"}
        )

    assert written["ok"] is True
    assert written["previous_count"] == 0
    assert written["count"] == 1
    assert read["count"] == 1
    assert read["models"] == written["models"]

    text = path.read_text(encoding="utf-8")
    outer = sexpr.root(text)
    footprint = sexpr.find_list(text, outer, "footprint")
    assert footprint is not None
    assert sexpr.find_list(text, footprint, "model") is not None


async def test_open_library_item_reports_an_unavailable_kicad(
    mcp_no_kicad, house
) -> None:
    config, _ = house

    async with mcp_no_kicad(env={"KICAD_CONFIG_HOME": str(config)}) as server:
        result = await server.call_tool(
            "open_library_item", {"lib_id": "house:NEW", "document_type": "symbol"}
        )

    assert result["ok"] is False
    assert result["status"] == "kicad_unavailable"
    assert result["retryable"] is True
