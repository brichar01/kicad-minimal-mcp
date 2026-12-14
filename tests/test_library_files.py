"""Unit tests for the direct-to-file library writers."""

from __future__ import annotations

from pathlib import Path

import pytest

from kicad_minimal_mcp.library import footprint_settings, models, sexpr, symbols, tables

SYMBOL_LIB = """(kicad_symbol_lib
\t(version 20261106)
\t(generator "kicad_symbol_editor")
\t(generator_version "10.99")
\t(symbol "EXISTING"
\t\t(exclude_from_sim no)
\t\t(in_bom yes)
\t\t(on_board yes)
\t\t(property "Reference" "U"
\t\t\t(at 0 0 0)
\t\t\t(show_name no)
\t\t\t(do_not_autoplace no)
\t\t\t(effects
\t\t\t\t(font
\t\t\t\t\t(size 1.27 1.27)
\t\t\t\t)
\t\t\t)
\t\t)
\t)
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


def spec(name: str = "NEW", **overrides: object) -> symbols.SymbolSpec:
    fields = [
        symbols.SymbolField(name="Reference", text="U", at=symbols.PointMm(0.0, 5.08)),
        symbols.SymbolField(name="Value", text="PN1", at=symbols.PointMm(0.0, -5.08)),
        symbols.SymbolField(
            name="Footprint",
            text="house:PN1_P",
            at=symbols.PointMm(0.0, -7.62),
            visible=False,
            allow_auto_place=True,
        ),
    ]

    return symbols.SymbolSpec(name=name, fields=fields, **overrides)  # type: ignore[arg-type]


def test_add_symbol_appends_an_entry_and_keeps_the_rest(tmp_path: Path) -> None:
    text = symbols.add_symbol(SYMBOL_LIB, spec())

    root = sexpr.root(text)
    names = [
        sexpr.string_values(text, child.span)[0]
        for child in sexpr.child_lists(text, root)
        if sexpr.head(text, child.span) == "symbol"
    ]

    assert names == ["EXISTING", "NEW"]
    assert '(property "Footprint" "house:PN1_P"' in text
    assert "(hide yes)" in text
    assert "(embedded_fonts no)" in text
    assert text.count('(symbol "EXISTING"') == 1


def test_add_symbol_refuses_an_existing_name() -> None:
    with pytest.raises(ValueError, match="already exists"):
        symbols.add_symbol(SYMBOL_LIB, spec("EXISTING"))


def test_add_symbol_refuses_a_colon_in_the_name() -> None:
    with pytest.raises(ValueError, match="must not contain"):
        symbols.add_symbol(SYMBOL_LIB, spec("house:NEW"))


def test_symbol_attributes_and_pin_settings() -> None:
    text = symbols.add_symbol(
        SYMBOL_LIB,
        spec(exclude_from_sim=True, in_bom=False, show_pin_numbers=False),
    )

    assert "(exclude_from_sim yes)" in text
    assert "(in_bom no)" in text
    assert "(pin_numbers (hide yes))" in text
    assert "(pin_names" in text
    assert "(offset 1.016)" in text


def test_quote_round_trips_kicad_escapes() -> None:
    original = 'a "quoted" \\ value\nand a tab\t'
    quoted = sexpr.quote(original)
    text = f"(x {quoted})"

    assert quoted.startswith('"') and quoted.endswith('"')
    assert sexpr.string_values(text, sexpr.root(text)) == [original]


def test_number_formatting() -> None:
    assert sexpr.number(0.0) == "0"
    assert sexpr.number(-0.0) == "0"
    assert sexpr.number(1.0) == "1"
    assert sexpr.number(1.27) == "1.27"
    assert sexpr.number(0.05) == "0.05"


def test_write_models_replaces_the_blocks_and_keeps_the_footprint() -> None:
    first = models.Model(
        filename="/tmp/a.step", rotation=models.Vector3D(0.0, 0.0, 90.0)
    )
    text = models.write_models(FOOTPRINT, [first], "Test_Pad")

    assert '(model "/tmp/a.step"' in text
    assert "(rotate" in text
    assert "(xyz 0 0 90)" in text
    assert '(pad "1" smd roundrect' in text
    assert models.read_models(text, "Test_Pad") == [first]

    second = models.Model(
        filename="/tmp/b.step",
        scale=models.Vector3D(2.0, 1.0, 1.0),
        offset=models.Vector3D(0.5, 0.0, -0.1),
        visible=False,
        opacity=0.5,
    )
    replaced = models.write_models(text, [second], "Test_Pad")

    assert replaced.count("(model ") == 1
    assert "(hide yes)" in replaced
    assert "(opacity 0.5000)" in replaced
    assert models.read_models(replaced, "Test_Pad") == [second]


def test_write_models_clears_the_list() -> None:
    text = models.write_models(
        FOOTPRINT, [models.Model(filename="/tmp/a.step")], "Test_Pad"
    )
    cleared = models.write_models(text, [], "Test_Pad")

    assert "(model " not in cleared
    assert models.read_models(cleared, "Test_Pad") == []
    assert cleared == FOOTPRINT


def test_models_refuse_another_footprint_name() -> None:
    with pytest.raises(ValueError, match="holds 'Test_Pad', not 'Other'"):
        models.read_models(FOOTPRINT, "Other")


def test_footprint_settings_default_to_empty() -> None:
    settings = footprint_settings.read_settings(FOOTPRINT, "Test_Pad")

    assert settings.mounting_style is None
    assert settings.solder_mask_margin_mm is None
    assert settings.other_attributes == []


def test_write_footprint_settings_sets_attr_and_mask_margin() -> None:
    settings = footprint_settings.FootprintSettings(
        mounting_style="smd", solder_mask_margin_mm=0.1
    )
    text = footprint_settings.write_settings(FOOTPRINT, settings, "Test_Pad")

    assert "(attr smd)" in text
    assert "(solder_mask_margin 0.1)" in text
    assert '(pad "1" smd roundrect' in text
    assert footprint_settings.read_settings(text, "Test_Pad") == settings


def test_write_footprint_settings_keeps_other_attributes() -> None:
    original = FOOTPRINT.replace('(layer "F.Cu")', '(layer "F.Cu")\n\t(attr smd dnp)')
    settings = footprint_settings.read_settings(original, "Test_Pad")
    assert settings.other_attributes == ["dnp"]

    clear = footprint_settings.FootprintSettings(
        mounting_style=None,
        other_attributes=settings.other_attributes,
        solder_mask_margin_mm=0.1,
    )
    text = footprint_settings.write_settings(original, clear, "Test_Pad")

    assert "(attr dnp)" in text
    assert "(solder_mask_margin 0.1)" in text
    assert text.count("(attr ") == 1


def test_model_parse_defaults_and_validation() -> None:
    parsed = models.Model.parse({"filename": "/tmp/a.step"})

    assert parsed.scale == models.Vector3D(1.0, 1.0, 1.0)
    assert parsed.rotation == models.Vector3D()
    assert parsed.offset == models.Vector3D()
    assert parsed.visible is True
    assert parsed.opacity == 1.0

    with pytest.raises(ValueError, match="opacity"):
        models.Model.parse({"filename": "/tmp/a.step", "opacity": 2.0})

    with pytest.raises(ValueError, match="requires filename"):
        models.Model.parse({})


def write_table(directory: Path, name: str, rows: str) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    table = directory / name
    table.write_text(
        f"({name.replace('-', '_')}\n\t(version 7)\n{rows})\n",
        encoding="utf-8",
    )

    return table


def test_resolve_reads_the_newest_table_first(tmp_path: Path) -> None:
    library = tmp_path / "house.kicad_sym"
    library.write_text(SYMBOL_LIB, encoding="utf-8")
    old = tmp_path / "config" / "9.0"
    new = tmp_path / "config" / "10.0"
    write_table(
        old,
        "sym-lib-table",
        '\t(lib (name "house") (type "KiCad") (uri "/nonexistent/old.kicad_sym"))\n',
    )
    write_table(
        new,
        "sym-lib-table",
        f'\t(lib (name "house") (type "KiCad") (uri "{library}"))\n',
    )

    location = tables.resolve(
        tables.LibraryKind.SYMBOL, "house", "NEW", roots=[tmp_path / "config"]
    )

    assert location.uri == str(library)
    assert location.table == new / "sym-lib-table"
    assert location.path == library


def test_resolve_expands_environment_variables(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    library = tmp_path / "house.kicad_sym"
    library.write_text(SYMBOL_LIB, encoding="utf-8")
    monkeypatch.setenv("TEST_HOUSE", str(tmp_path))
    table_root = tmp_path / "config"
    write_table(
        table_root / "10.0",
        "sym-lib-table",
        '\t(lib (name "house") (type "KiCad") (uri "${TEST_HOUSE}/house.kicad_sym"))\n',
    )

    location = tables.resolve(
        tables.LibraryKind.SYMBOL, "house", "NEW", roots=[table_root]
    )

    assert location.path == library


def test_resolve_reports_an_unset_variable(tmp_path: Path) -> None:
    table_root = tmp_path / "config"
    write_table(
        table_root / "10.0",
        "sym-lib-table",
        '\t(lib (name "house") (type "KiCad") (uri "${MCP_TEST_UNSET}/x.kicad_sym"))\n',
    )

    with pytest.raises(ValueError, match="MCP_TEST_UNSET"):
        tables.resolve(tables.LibraryKind.SYMBOL, "house", "NEW", roots=[table_root])


def test_resolve_refuses_a_non_file_library(tmp_path: Path) -> None:
    table_root = tmp_path / "config"
    write_table(
        table_root / "10.0",
        "sym-lib-table",
        '\t(lib (name "house") (type "HTTP") (uri "https://example.invalid/parts"))\n',
    )

    with pytest.raises(ValueError, match="not a file library"):
        tables.resolve(tables.LibraryKind.SYMBOL, "house", "NEW", roots=[table_root])


def test_resolve_footprint_path(tmp_path: Path) -> None:
    pretty = tmp_path / "house.pretty"
    pretty.mkdir()
    (pretty / "Test_Pad.kicad_mod").write_text(FOOTPRINT, encoding="utf-8")
    table_root = tmp_path / "config"
    write_table(
        table_root / "10.0",
        "fp-lib-table",
        f'\t(lib (name "house") (type "KiCad") (uri "{pretty}"))\n',
    )

    location = tables.resolve(
        tables.LibraryKind.FOOTPRINT, "house", "Test_Pad", roots=[table_root]
    )

    assert location.path == pretty / "Test_Pad.kicad_mod"


def test_write_text_replaces_the_file_and_keeps_permissions(tmp_path: Path) -> None:
    path = tmp_path / "lib.kicad_sym"
    path.write_text("old", encoding="utf-8")
    path.chmod(0o640)

    tables.write_text(path, "new")

    assert path.read_text(encoding="utf-8") == "new"
    assert path.stat().st_mode & 0o777 == 0o640
    assert list(tmp_path.iterdir()) == [path]
