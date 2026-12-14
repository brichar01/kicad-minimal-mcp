# kicad-minimal-mcp

A minimal MCP server for authoring KiCad footprints and footprint libraries.

## Status

This repository currently contains the project setup, a review of the current
KiCad 11.0 IPC API from source, and a minimal MCP scaffold with `kicad_status`,
`get_open_documents`, the footprint item tools, the symbol item tools, the
schematic tools (`get_schematic_items`, `get_schematic_hierarchy`,
`write_schematic_items`, `delete_schematic_items`, `save_schematic`,
`revert_schematic`, `place_schematic_symbol`, `export_schematic_pdf`, and
`export_schematic_bom`), and the library-file tools
(`create_library_symbol`, `export_symbol_svg`, `get_footprint_models`,
`write_footprint_models`, `get_footprint_settings`,
`write_footprint_settings`, and `open_library_item`).

The project targets the **KiCad 11.0 IPC API**. Everything that edits library
content goes through IPC except the three things the API cannot express:
creating a symbol entry, attaching a 3D model to a library footprint, and
setting a footprint's own mounting style and solder mask expansion. Those are
written straight to the `.kicad_sym` and `.kicad_mod` files by
`create_library_symbol`, `write_footprint_models`, and
`write_footprint_settings`, which change only the blocks or forms they own and
leave the rest of the file alone. Their payloads mirror the KiCad message they
stand in for, so they can move to the IPC command when KiCad gains one. There is
still no 10.x fallback, no general library-file editing, and no library
registration; a blank footprint is still created in the footprint editor.

See [`docs/kicad-11-ipc-review.md`](docs/kicad-11-ipc-review.md) for the
implemented/unimplemented interface inventory, binding gaps, the end-to-end
workflow, and the proposed IPC-only MCP tool surface.

## Setup

```sh
uv sync
```

Dependencies:

- `kicad-python` main / 0.9.x - official Python bindings for the 11.0 IPC API
- `mcp[cli]` 2.x - Python MCP SDK (uses `MCPServer`; `FastMCP` was removed in
  MCP SDK 2.x)

### Local bindings checkout

`pyproject.toml` uses a uv path source so the server runs against the sibling
`kicad-python` checkout rather than a released wheel:

```toml
[tool.uv.sources]
kicad-python = { path = "../kicad-python", editable = true }
```

After changing the checkout (including its `kicad` proto submodule), refresh
the environment and confirm the source location:

```sh
uv sync
uv pip show kicad-python   # Editable project location: .../kicad-python
```

The `kicad_status` tool reports the connected KiCad build, the API version the
bindings were generated from, and the open board if one is loaded.
`get_open_documents` lists the open documents and can filter by type (`pcb`,
`schematic`, `symbol`, `footprint`, `drawing_sheet`, or `project`); footprint
results include the `lib_id` needed by the item-editing commands. With the
default `all` filter, document types whose editor is not open are reported in
`unavailable_document_types` rather than failing the request.

`get_footprint_items` reads the elements of the open footprint editor document.
It returns pads, fields, text, and graphics in millimetres relative to the
footprint origin, with optional filtering by item type or item UUIDs. Pads
include their copper-layer shapes and sizes, padstack layers, and drill data;
fields include their text, visibility, layer, and text attributes.

`write_footprint_items` applies item specifications in the same shape returned
by `get_footprint_items`. It groups changes into one `BeginCommit` /
`EndCommit` transaction, optionally removes existing non-field items, updates
mandatory fields by `field_id` and other items by `id`, creates new items with
fresh UUIDs, and saves the footprint back to its library entry. Supported item
types are pads, fields, text, text boxes, and graphic segments, arcs, circles,
rectangles, and beziers.

`save_footprint_as` writes the open footprint into a library entry with KiCad's
`SaveCopyOfDocument` command, creating or replacing `library:name`. This is how a
new footprint is persisted: the footprint editor has no blank-item creation
command, so the footprint starts as the placeholder entry `Untitled` (or with no
library id when the tree has no selection), its items are written with
`save: false`, and this tool then gives it a name. Saving the placeholder would
write an `Untitled` entry into the library, or open the modal Save As dialog
when no library is selected, so a write with `save: true` is refused with
`invalid_request` while the footprint is unnamed. The command writes a copy: the
editor keeps its document, so reopen the saved entry before editing further.

`get_symbol_items` reads the symbol open in the symbol editor. It returns the
symbol-level definition (library id, symbol type, unit count, body styles,
keywords, footprint filters, and exclusion attributes) plus every child item:
mandatory and user fields, pins, text, text boxes, graphics, tables, and
bitmaps. Because it reads the whole definition rather than the flat item list,
each item carries the `unit` and `body_style` it belongs to (or `null` when it
is common to all units or body styles; KiCad's explicit zero is reported the
same way). Pins include their name, number,
electrical type, shape, orientation, length, alternate modes, and text sizes.
Symbol fields have no UUID in the IPC API, so their `id` is `null` and they
cannot be selected with `item_ids`.

`delete_footprint_items` removes selected items by UUID in the same atomic
commit flow and optionally saves the footprint.

`write_symbol_items` applies item specifications in the same shape returned by
`get_symbol_items`. It validates the specs against the open symbol, groups the
edit into one `BeginCommit` / `EndCommit` transaction, optionally removes all
existing non-field items, updates existing items by `id`, creates new items,
and saves the symbol back to its library entry. Writable item types are pins,
text, text boxes, and graphics (arc, circle, rectangle, bezier, polygon,
ellipse, and ellipse arc). `created_items` reports the items KiCad created,
including the UUIDs it assigned. Saving regenerates every child item UUID, so
re-read the symbol before the next edit.

The three changes the IPC API cannot express are refused with an
`invalid_request` result by the item writers instead of being applied silently:

- fields are read-only, since KiCad rejects field create and update commands;
- new items cannot be assigned a `unit` or `body_style`, so they are common to
  all units and body styles;
- updating an item that belongs to a specific unit or body style in a
  multi-unit or multi-body-style symbol is refused, because KiCad clears those
  tags when an item is updated.

`delete_symbol_items` removes selected items by UUID in the same atomic commit
flow and optionally saves the symbol. Symbol fields have no UUID, so they cannot
be deleted through the API.

`create_library_symbol` writes a new symbol entry into a `.kicad_sym` file. The
symbol editor's IPC commands can edit the child items of an open symbol but
refuse a whole-symbol create, and no library command adds an entry, so this is
the only way to start a symbol. The entry is written in the form the symbol
editor writes: the mandatory fields, attributes, `ki_keywords`, and
`ki_fp_filters`. Reference, Value, Footprint, Datasheet, and Description come
from named arguments, and `fields` overrides them by name (`text`, `at`,
`visible`, `show_name`, `allow_auto_place`) and appends user fields. Field
positions matter: they cannot be moved through IPC afterwards, so set them
against the body the symbol will have. The symbol is then opened with
`open_library_item` and its pins and graphics written with
`write_symbol_items`. The library is resolved through `sym-lib-table` under
KiCad's configuration directory (`KICAD_CONFIG_HOME`,
`$XDG_CONFIG_HOME/kicad`, or `~/.config/kicad`, newest version first), and only
a KiCad-format library is supported. An existing name is refused.

`get_footprint_models` and `write_footprint_models` read and replace the 3D
models of a library footprint. The payload is the `Footprint3DModel` message:
`filename`, `scale`, `rotation`, `offset`, `visible`, and `opacity`, with
`x`/`y`/`z` in each vector; offsets are millimetres, rotations degrees, and
scales factors. The IPC API carries models only inside a serialized footprint,
the footprint editor's item commands cannot see them, and a whole-footprint
replace is refused there, so the writer edits the `(model ...)` blocks of the
`.kicad_mod` file. Write models after the footprint's items are final: a later
`write_footprint_items` save rewrites the file from the editor's copy, which
does not carry models. `missing_files` lists absolute model paths that do not
exist.

`get_footprint_settings` and `write_footprint_settings` read and set a library
footprint's mounting style (`smd`, `through_hole`, `unspecified`) and its
solder mask expansion. KiCad 11 exposes neither over IPC: the footprint
editor's default container is the footprint itself, and a whole-footprint
update is refused there. They are the top-level `(attr ...)` and
`(solder_mask_margin ...)` forms of the `.kicad_mod` file, so the writer
replaces those forms and leaves the rest of the footprint byte-for-byte as it
was. `other_attributes` preserves flags such as `dnp` and `board_only`. Write
the settings after the footprint's items are final, for the same reason models
are written last.

`open_library_item` loads `Library:Name` into the symbol or footprint editor
with KiCad's `OpenLibraryItem` command. It is how a library item gets into an
editor without a human clicking through the library tree, and it is what makes
the item writers usable on a library file that was just written.

`create_library_symbol`, `write_footprint_models`, and
`write_footprint_settings` replace their file atomically and then ask a running
KiCad to reload the library. `reloaded` reports whether KiCad answered; the file
is already written either way, so all three tools work with KiCad closed.

`get_schematic_items` reads the items of the open schematic across every sheet,
not just the sheet the editor displays. It returns lines, junctions,
no-connects, bus entries, text, text boxes, local/global/hierarchical/directive
labels, symbol instances, sheet symbols, graphics, rule areas, tables, images,
and groups in millimetres, with the same optional `item_type` grouping and
`item_ids` selection the symbol reader offers. Placing a symbol on a subsheet is
done by opening that sheet in KiCad; reads are not scoped by it.

`get_schematic_hierarchy` returns the sheet tree (root, per-sheet KIID path,
filename, page number) plus a depth-first flat listing and a sheet count.

`write_schematic_items` applies item specifications in the same shape returned
by `get_schematic_items`, restricted to the writable subset: lines, junctions,
no-connects, bus entries, text, text boxes, and the four label kinds. A spec
with an `id` updates that item, a spec without one creates a new item, and both
run in one `BeginCommit` / `EndCommit` transaction. Symbols, sheets, graphics,
rule areas, tables, bitmaps, and groups are refused with `invalid_request`
rather than edited partially. `dry_run` sends the same requests but drops the
commit, which previews an edit without adding an undo step. Saving is opt-in
(`save: false` by default), unlike the footprint and symbol writers.

KiCad prunes items that make no sense on commit. A junction that does not join
at least three wires, for example, is created successfully and then removed, so
the post-edit read cannot show it.

`delete_schematic_items` removes items by UUID in the same commit flow and
reports each ID's status and whether it is actually gone from the schematic.

`save_schematic` and `revert_schematic` persist the schematic, or discard unsaved
changes by reloading it from disk.

`place_schematic_symbol` places a library symbol at a millimetre position, with
optional orientation, unit, and reference designator. Libraries must already be
loaded, which is not the case in headless mode until they are loaded explicitly.

`export_schematic_pdf` and `export_schematic_bom` run KiCad's schematic export
jobs. The BOM exporter accepts a field preset name, DNP exclusion, symbol
grouping, and a variant; both report the job status and the files KiCad wrote.

`export_symbol_svg` plots a symbol to `<symbol>_unitN.svg` by wrapping
`kicad-cli sym export svg`. KiCad 11 has no IPC command for plotting a symbol,
so this is the one export that runs the CLI: the binary comes from `KICAD_CLI`
when set, otherwise from `PATH`. It takes an output directory, an optional
`lib_id` (the symbol open in the symbol editor by default), a colour theme, and
the black-and-white and hidden pin/field switches. The library is resolved
through `sym-lib-table`, so KiCad does not have to be running, but the CLI reads
the file from disk: unsaved editor changes are not plotted.

All tools return a consistent outcome envelope with `ok`, `status`,
`retryable`, and `error`. Connection failures report
`status: "kicad_unavailable"` and `retryable: true`; invalid requests report
`status: "invalid_request"` and `retryable: false`. Write and delete results
also include `applied` and `committed` so a caller can distinguish an IPC
failure from a successful commit that was intentionally left unsaved.

## KiCad prerequisites

KiCad 11 must be running with the API server enabled, or the MCP must start
KiCad in headless mode through `kicad-cli api-server`. In GUI mode the relevant
footprint, symbol, or schematic editor must already be open. Headless mode
requires a
pre-existing
footprint in an already-registered library, because the API cannot create a
blank footprint or register a library.

Set `KICAD_API_SOCKET` / `KICAD_API_TOKEN` if connecting to a non-default
instance.

## Running

```sh
uv run kicad-minimal-mcp
```

The server uses stdio transport. Example MCP client configuration:

```json
{
  "mcpServers": {
    "kicad": {
      "command": "uv",
      "args": ["run", "--directory", "/path/to/kicad-minimal-mcp", "kicad-minimal-mcp"]
    }
  }
}
```

### Verification without the GUI

A headless API server is enough to exercise the IPC connection. Inside
`just base shell`, whose `PATH` and `LD_LIBRARY_PATH` point at the installed
nightly (`$KICAD_INSTALL_DIR`, default `../kicad-install`):

```sh
kicad-cli api-server --socket /tmp/kicad/api.sock path/to/board.kicad_pcb
```

On the host, `KICAD_API_SOCKET=ipc:///tmp/kicad/api.sock` is the default Linux
socket. Calling `kicad_status` should then return `"connected": true`, the
KiCad version, and `"board_open": true` with the board name.

## Development

The review defines the IPC-only tool surface and the current gaps. The next
implementation step is a thin adapter over the 11.0 IPC protobuf commands for
the footprint editor, because `kicad-python` main does not yet expose a
dedicated footprint-editor wrapper. This remains pure IPC; there is no file
backend.

### Integration tests

The integration tests start a fake KiCad IPC socket, replay recorded
`ApiRequest`/`ApiResponse` exchanges, launch the MCP server over stdio, call its
tools through an MCP client, and verify the structured results.

```sh
just test
```

Recorded exchanges live in `tests/test_harness/ipc_recordings/`. To add a test,
record the required exchanges from the workspace nightly KiCad:

```sh
uv run python tests/test_harness/record_ipc_fixture.py \
    open-documents tests/test_harness/ipc_recordings/open_documents_footprint.bin \
    --document-type footprint
```

Then use the `mcp_integration` fixture in an async test, call the tool, and
finish with `server.assert_complete()`. See `AGENTS.md` in the workspace root
for the full workflow.
