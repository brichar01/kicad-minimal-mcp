"""Schematic document adapter and atomic item transactions."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import replace

from kipy import KiCad
from kipy.proto.common.types import KIID, DocumentSpecifier, KiCadObjectType
from kipy.schematic import Schematic
from kipy.schematic_types import SchematicItem, SheetInstance

from kicad_minimal_mcp.identifiers import ItemId
from kicad_minimal_mcp.results import Payload
from kicad_minimal_mcp.schematic.items import (
    ItemSpec,
    apply_spec,
    build_item,
    item_record,
    item_to_payload,
    read_back_types,
)
from kicad_minimal_mcp.transactions import (
    DeleteSummary,
    WriteSummary,
    apply_in_commit,
    delete_in_commit,
)


def schematic_editor(kicad: KiCad, document: DocumentSpecifier) -> Schematic:
    """Wrap an open schematic document in the item API."""
    return Schematic(kicad._client, document)


def read_items(
    schematic: Schematic,
    types: Sequence[KiCadObjectType.ValueType] | None = None,
) -> list[SchematicItem]:
    """Read schematic items, filtered to ``types`` when given."""
    return list(schematic.get_items(types))


def items_by_id(
    schematic: Schematic,
    item_ids: Iterable[ItemId],
) -> dict[ItemId, SchematicItem]:
    """Read items by UUID, keyed by the UUID it was asked for."""
    items = schematic.get_items_by_id(
        [KIID(value=str(item_id)) for item_id in item_ids]
    )

    return {item.id.value: item for item in items}


def sheet_to_payload(sheet: SheetInstance) -> Payload:
    return {
        "name": sheet.name,
        "filename": sheet.filename,
        "page_number": sheet.page_number,
        "path": [kiid.value for kiid in sheet.path.path],
        "path_human_readable": sheet.path.path_human_readable,
        "children": [sheet_to_payload(child) for child in sheet.children],
    }


def _sheet_entry(sheet: SheetInstance) -> Payload:
    """Return one sheet without its children, for the flat listing."""
    return {
        "name": sheet.name,
        "page_number": sheet.page_number,
        "path_human_readable": sheet.path.path_human_readable,
    }


def hierarchy_payload(schematic: Schematic) -> Payload:
    """Return the sheet tree, plus a depth-first flat list of every sheet."""
    hierarchy = schematic.get_hierarchy()
    top_level = [sheet_to_payload(sheet) for sheet in hierarchy.top_level_sheets]

    return {
        "root": top_level[0] if top_level else None,
        "sheet_count": len(list(hierarchy)),
        "sheets": top_level,
        "all_sheets": [_sheet_entry(sheet) for sheet in hierarchy],
    }


def write_item_specs(
    schematic: Schematic,
    specs: Sequence[ItemSpec],
    *,
    save: bool,
    commit_message: str,
    dry_run: bool,
) -> WriteSummary:
    """Apply item specifications in one commit and report what changed.

    Specs with an ``id`` update that item; specs without one create a new item.
    The existing items are read before the commit opens, so a spec naming an item
    that is not in the schematic is rejected without touching the document.

    ``dry_run`` applies the same edits but drops the commit instead of pushing
    it, which is how a caller previews a change without adding an undo step.
    """
    creates = [spec for spec in specs if spec.item_id is None]
    updates = [spec for spec in specs if spec.item_id is not None]
    existing = (
        items_by_id(
            schematic,
            sorted({spec.item_id for spec in updates if spec.item_id is not None}),
        )
        if updates
        else {}
    )

    def commit() -> list[SchematicItem]:
        created: list[SchematicItem] = []

        for spec in updates:
            target = existing.get(spec.item_id or "")
            if target is None:
                raise ValueError(
                    f"item {spec.item_id!r} is not part of the open schematic"
                )

            schematic.update_items(apply_spec(target, spec))

        for spec in creates:
            created.extend(schematic.create_items(build_item(spec)))

        return created

    if dry_run:
        pending = schematic.begin_commit()
        try:
            created = commit()
        finally:
            schematic.drop_commit(pending)

        saved = False
    else:
        created, saved = apply_in_commit(schematic, commit_message, commit, save=save)

    final_items = read_items(schematic, read_back_types(spec.kind for spec in specs))

    return WriteSummary(
        saved=saved,
        removed_count=0,
        updated_count=len(updates),
        created_count=len(created),
        final_count=len(final_items),
        final_summary=Counter(item_record(item).category for item in final_items),
        created_items=[item_to_payload(item) for item in created],
    )


def delete_items_by_id(
    schematic: Schematic,
    item_ids: Sequence[ItemId],
    *,
    save: bool,
) -> DeleteSummary:
    """Delete items by UUID in one commit and report each one's outcome."""
    report, saved = delete_in_commit(schematic, item_ids, "", save=save)
    final_items = read_items(schematic)
    remaining = {item.id.value for item in final_items}
    deleted_items = [
        replace(deletion, removed=deletion.item_id not in remaining)
        for deletion in report
    ]

    return DeleteSummary(
        saved=saved,
        item_ids=item_ids,
        deleted_items=deleted_items,
        final_count=len(final_items),
        final_summary=Counter(item_record(item).category for item in final_items),
    )
