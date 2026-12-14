"""Schematic item catalog, read payloads, and write specifications."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from kipy.proto.common.types import KiCadObjectType
from kipy.proto.schematic.schematic_types_pb2 import (
    BusEntryType,
    SchematicLabelShape,
    SchematicLabelSpinStyle,
    SchematicLineType,
    SchematicSymbolOrientation,
)
from kipy.schematic_types import (
    BaseLabel,
    BusEntry,
    DirectiveLabel,
    GlobalLabel,
    Group,
    HierarchicalLabel,
    Junction,
    LocalLabel,
    NoConnectMarker,
    SchematicGraphicShape,
    SchematicImage,
    SchematicItem,
    SchematicLine,
    SchematicRuleArea,
    SchematicSymbolInstance,
    SchematicTable,
    SchematicText,
    SchematicTextBox,
    ShapeLabel,
    SheetSymbol,
)

from kicad_minimal_mcp.enums import enum_converter
from kicad_minimal_mcp.identifiers import ItemId
from kicad_minimal_mcp.parsing import (
    mapping,
    number,
    optional,
    required,
    text,
)
from kicad_minimal_mcp.results import Payload
from kicad_minimal_mcp.type_filters import Category, TypeFilter
from kicad_minimal_mcp.units import PointMm, SizeMm, api_from_mm, mm_from_api


class SchematicItemType(StrEnum):
    """The item groups a schematic read can select."""

    BUS_ENTRY = "bus_entry"
    GRAPHIC = "graphic"
    GROUP = "group"
    IMAGE = "image"
    JUNCTION = "junction"
    LABEL = "label"
    LINE = "line"
    NO_CONNECT = "no_connect"
    RULE_AREA = "rule_area"
    SHEET = "sheet"
    SYMBOL = "symbol"
    TABLE = "table"
    TEXT = "text"


#: Canonical group names mapped to the IPC object types KiCad returns for them.
#: The type order matches kicad-python's typed readers, so a group read sends the
#: same request whether it comes from a typed helper or from this table.
SCHEMATIC_ITEM_TYPES = TypeFilter(
    noun="schematic item type",
    prefix="kot_sch_",
    values={
        SchematicItemType.LINE: (KiCadObjectType.KOT_SCH_LINE,),
        SchematicItemType.JUNCTION: (KiCadObjectType.KOT_SCH_JUNCTION,),
        SchematicItemType.NO_CONNECT: (KiCadObjectType.KOT_SCH_NO_CONNECT,),
        SchematicItemType.BUS_ENTRY: (
            KiCadObjectType.KOT_SCH_BUS_WIRE_ENTRY,
            KiCadObjectType.KOT_SCH_BUS_BUS_ENTRY,
        ),
        SchematicItemType.TEXT: (
            KiCadObjectType.KOT_SCH_TEXT,
            KiCadObjectType.KOT_SCH_TEXTBOX,
        ),
        SchematicItemType.LABEL: (
            KiCadObjectType.KOT_SCH_LABEL,
            KiCadObjectType.KOT_SCH_GLOBAL_LABEL,
            KiCadObjectType.KOT_SCH_HIER_LABEL,
            KiCadObjectType.KOT_SCH_DIRECTIVE_LABEL,
        ),
        SchematicItemType.SYMBOL: (KiCadObjectType.KOT_SCH_SYMBOL,),
        SchematicItemType.SHEET: (KiCadObjectType.KOT_SCH_SHEET,),
        SchematicItemType.GRAPHIC: (KiCadObjectType.KOT_SCH_SHAPE,),
        SchematicItemType.RULE_AREA: (KiCadObjectType.KOT_SCH_RULE_AREA,),
        SchematicItemType.TABLE: (KiCadObjectType.KOT_SCH_TABLE,),
        SchematicItemType.IMAGE: (KiCadObjectType.KOT_SCH_BITMAP,),
        SchematicItemType.GROUP: (KiCadObjectType.KOT_SCH_GROUP,),
    },
    aliases={
        "bitmap": SchematicItemType.IMAGE,
        "bitmaps": SchematicItemType.IMAGE,
        "bus": SchematicItemType.BUS_ENTRY,
        "bus_entries": SchematicItemType.BUS_ENTRY,
        "graphics": SchematicItemType.GRAPHIC,
        "groups": SchematicItemType.GROUP,
        "images": SchematicItemType.IMAGE,
        "junctions": SchematicItemType.JUNCTION,
        "labels": SchematicItemType.LABEL,
        "lines": SchematicItemType.LINE,
        "no_connects": SchematicItemType.NO_CONNECT,
        "rule_area": SchematicItemType.RULE_AREA,
        "rule_areas": SchematicItemType.RULE_AREA,
        "shape": SchematicItemType.GRAPHIC,
        "shapes": SchematicItemType.GRAPHIC,
        "sheet_symbol": SchematicItemType.SHEET,
        "sheet_symbols": SchematicItemType.SHEET,
        "sheets": SchematicItemType.SHEET,
        "symbols": SchematicItemType.SYMBOL,
        "tables": SchematicItemType.TABLE,
        "text_box": SchematicItemType.TEXT,
        "text_boxes": SchematicItemType.TEXT,
        "textbox": SchematicItemType.TEXT,
        "texts": SchematicItemType.TEXT,
        "wires": SchematicItemType.LINE,
    },
)

#: Payload ``type`` for each wrapper, in isinstance-check order.
_KINDS: tuple[tuple[type, str], ...] = (
    (SchematicLine, "line"),
    (Junction, "junction"),
    (NoConnectMarker, "no_connect"),
    (BusEntry, "bus_entry"),
    (SchematicText, "text"),
    (SchematicTextBox, "text_box"),
    (LocalLabel, "label"),
    (GlobalLabel, "global_label"),
    (HierarchicalLabel, "hierarchical_label"),
    (DirectiveLabel, "directive_label"),
    (SchematicSymbolInstance, "symbol"),
    (SheetSymbol, "sheet"),
    (SchematicGraphicShape, "graphic"),
    (SchematicRuleArea, "rule_area"),
    (SchematicTable, "table"),
    (SchematicImage, "image"),
    (Group, "group"),
)

_KIND_CATEGORIES: Mapping[str, Category] = {
    "line": Category.LINES,
    "junction": Category.JUNCTIONS,
    "no_connect": Category.NO_CONNECTS,
    "bus_entry": Category.BUS_ENTRIES,
    "text": Category.TEXTS,
    "text_box": Category.TEXT_BOXES,
    "label": Category.LABELS,
    "global_label": Category.LABELS,
    "hierarchical_label": Category.LABELS,
    "directive_label": Category.LABELS,
    "symbol": Category.SYMBOLS,
    "sheet": Category.SHEETS,
    "graphic": Category.GRAPHICS,
    "rule_area": Category.RULE_AREAS,
    "table": Category.TABLES,
    "image": Category.BITMAPS,
    "group": Category.GROUPS,
}

_KIND_ITEM_TYPES: Mapping[str, SchematicItemType] = {
    "line": SchematicItemType.LINE,
    "junction": SchematicItemType.JUNCTION,
    "no_connect": SchematicItemType.NO_CONNECT,
    "bus_entry": SchematicItemType.BUS_ENTRY,
    "text": SchematicItemType.TEXT,
    "text_box": SchematicItemType.TEXT,
    "label": SchematicItemType.LABEL,
    "global_label": SchematicItemType.LABEL,
    "hierarchical_label": SchematicItemType.LABEL,
    "directive_label": SchematicItemType.LABEL,
    "symbol": SchematicItemType.SYMBOL,
    "sheet": SchematicItemType.SHEET,
    "graphic": SchematicItemType.GRAPHIC,
    "rule_area": SchematicItemType.RULE_AREA,
    "table": SchematicItemType.TABLE,
    "image": SchematicItemType.IMAGE,
    "group": SchematicItemType.GROUP,
}


@dataclass(frozen=True)
class SchematicItemRecord:
    """A read item: its payload plus the group and category it belongs to."""

    kind: str
    payload: Payload

    @property
    def item_id(self) -> ItemId | None:
        identifier = self.payload.get("id")

        return identifier if isinstance(identifier, str) else None

    @property
    def item_type(self) -> SchematicItemType:
        return _KIND_ITEM_TYPES[self.kind]

    @property
    def category(self) -> Category:
        return _KIND_CATEGORIES[self.kind]


def normalise_item_type(item_type: str) -> SchematicItemType | None:
    return SCHEMATIC_ITEM_TYPES.normalise(item_type)


def object_types(
    item_type: SchematicItemType | None,
) -> list[KiCadObjectType.ValueType] | None:
    """Return the IPC object types for a group, or ``None`` for every type."""
    if item_type is None:
        return None

    return [
        KiCadObjectType.ValueType(int(value))
        for value in SCHEMATIC_ITEM_TYPES[item_type]
    ]


def read_back_types(kinds: Iterable[str]) -> list[KiCadObjectType.ValueType]:
    """Return the object types covering the written item kinds.

    Write results report the document after the edit, so the caller reads back
    the groups the written items belong to rather than the whole schematic.
    """
    wanted = {_KIND_ITEM_TYPES[kind] for kind in kinds}
    types: list[KiCadObjectType.ValueType] = []

    for item_type, item_types in SCHEMATIC_ITEM_TYPES.items():
        if item_type in wanted:
            types.extend(KiCadObjectType.ValueType(int(value)) for value in item_types)

    return types


def item_kind(item: SchematicItem) -> str:
    for wrapper, kind in _KINDS:
        if isinstance(item, wrapper):
            return kind

    return "other"


def item_record(item: SchematicItem) -> SchematicItemRecord:
    return SchematicItemRecord(kind=item_kind(item), payload=item_to_payload(item))


def item_to_payload(item: SchematicItem) -> Payload:
    """Convert a schematic item into the JSON form the tools report."""
    kind = item_kind(item)
    payload: Payload = {"type": kind, "id": item.id.value}

    if isinstance(item, SchematicLine):
        payload["line_type"] = SchematicLineType.Name(item.type)
        payload["start"] = PointMm.from_vector(item.start).to_payload()
        payload["end"] = PointMm.from_vector(item.end).to_payload()
    elif isinstance(item, Junction):
        payload["position"] = PointMm.from_vector(item.position).to_payload()
        payload["diameter_mm"] = mm_from_api(item.diameter)
    elif isinstance(item, NoConnectMarker):
        payload["position"] = PointMm.from_vector(item.position).to_payload()
        payload["size_mm"] = mm_from_api(item.size)
    elif isinstance(item, BusEntry):
        payload["entry_type"] = BusEntryType.Name(item.type)
        payload["position"] = PointMm.from_vector(item.position).to_payload()
        payload["offset"] = PointMm.from_vector(item.size).to_payload()
    elif isinstance(item, SchematicText):
        payload["value"] = item.value
        payload["position"] = PointMm.from_vector(item.position).to_payload()
        payload["size"] = SizeMm.from_vector(item.text.attributes.size).to_payload()
    elif isinstance(item, SchematicTextBox):
        payload["value"] = item.value
        payload["top_left"] = PointMm.from_vector(item.top_left).to_payload()
        payload["bottom_right"] = PointMm.from_vector(item.bottom_right).to_payload()
    elif isinstance(item, BaseLabel):
        payload["text"] = item.text.value
        payload["position"] = PointMm.from_vector(item.position).to_payload()
        payload["spin_style"] = SchematicLabelSpinStyle.Name(item.spin_style)
        if isinstance(item, GlobalLabel | HierarchicalLabel | DirectiveLabel):
            payload["shape"] = SchematicLabelShape.Name(item.shape)
    elif isinstance(item, SchematicSymbolInstance):
        attributes = item.attributes
        payload["reference"] = item.reference
        payload["value"] = item.value
        payload["lib_id"] = str(item.definition.id)
        payload["unit"] = item.unit
        payload["position"] = PointMm.from_vector(item.position).to_payload()
        payload["orientation"] = SchematicSymbolOrientation.Name(
            item.transform.orientation
        )
        payload["mirror_x"] = item.transform.mirror_x
        payload["mirror_y"] = item.transform.mirror_y
        payload["dnp"] = attributes.do_not_populate
        payload["exclude_from_bom"] = attributes.exclude_from_bill_of_materials
        payload["exclude_from_board"] = attributes.exclude_from_board
        payload["exclude_from_simulation"] = attributes.exclude_from_simulation
    elif isinstance(item, SheetSymbol):
        payload["name"] = item.name_field.text.value
        payload["filename"] = item.filename_field.text.value
        payload["page_number"] = item.page_number
        payload["position"] = PointMm.from_vector(item.position).to_payload()
        payload["size"] = SizeMm.from_vector(item.size).to_payload()
        payload["pin_count"] = len(item.pins)
    elif isinstance(item, SchematicImage):
        payload["position"] = PointMm.from_vector(item.position).to_payload()
        payload["scale"] = item.image_scale
    elif isinstance(item, SchematicTable):
        payload["column_count"] = item.column_count
    elif isinstance(item, Group):
        # ``Group.items`` resolves members over IPC; the IDs come from the item itself.
        payload["name"] = item.name
        payload["item_ids"] = [kiid.value for kiid in item.item_ids]

    return payload


# --------------------------------------------------------------------------
# Write specifications
# --------------------------------------------------------------------------


#: Item kinds this tool can create and update.
WRITABLE_KINDS = (
    "line",
    "junction",
    "no_connect",
    "bus_entry",
    "text",
    "text_box",
    "label",
    "global_label",
    "hierarchical_label",
    "directive_label",
)

#: Item kinds that are readable but not writable yet.
READ_ONLY_KINDS = (
    "symbol",
    "sheet",
    "graphic",
    "rule_area",
    "table",
    "image",
    "group",
)


@dataclass(frozen=True)
class ItemSpec:
    """A parsed item specification: what to write, and which item to replace."""

    kind: str
    item_id: ItemId | None
    values: Mapping[str, object]


def parse_item_spec(data: object) -> ItemSpec:
    """Parse the MCP-facing item shape into a specification.

    ``type`` names the item kind and ``id`` selects an existing item to update;
    without an ``id`` the spec creates a new item. The remaining fields depend on
    the kind, and every field is optional when updating.
    """
    values = mapping(data, "item specification")
    kind = text(required(values, "type", "item specification"), "item.type")
    kind = kind.strip().lower().replace(" ", "_").replace("-", "_")

    if kind == "textbox":
        kind = "text_box"

    if kind in READ_ONLY_KINDS:
        raise ValueError(
            f"schematic {kind} items are read-only through this tool; "
            "edit them in the schematic editor"
        )

    if kind not in WRITABLE_KINDS:
        supported = ", ".join(WRITABLE_KINDS)
        raise ValueError(
            f"unsupported item type {kind!r}; expected one of: {supported}"
        )

    item_id = optional(values, "id", text, "item")

    return ItemSpec(kind=kind, item_id=item_id, values=values)


def build_item(spec: ItemSpec) -> SchematicItem:
    """Create a new item from a spec that has no ``id``."""
    builder = _BUILDERS[spec.kind]

    return builder(spec.values)


def apply_spec(item: SchematicItem, spec: ItemSpec) -> SchematicItem:
    """Apply a spec's fields to an existing item fetched by ID."""
    if item_kind(item) != spec.kind:
        raise ValueError(
            f"item {spec.item_id!r} is a {item_kind(item)}, not a {spec.kind}"
        )

    _UPDATERS[spec.kind](item, spec.values, "item")

    return item


def _position(values: Mapping[str, object], name: str) -> PointMm | None:
    value = values.get("position")

    return None if value is None else PointMm.parse(value, f"{name}.position")


#: Friendly line type names accepted by a write specification.
LINE_TYPE_ALIASES = {
    "wire": "SLT_WIRE",
    "bus": "SLT_BUS",
    "graphic": "SLT_GRAPHIC",
}


def _line_type(value: object, name: str) -> SchematicLineType.ValueType:
    if isinstance(value, str):
        value = LINE_TYPE_ALIASES.get(value.lower(), value)

    return enum_converter(SchematicLineType)(value, name)


def _line(item: SchematicLine, values: Mapping[str, object], name: str) -> None:
    start = values.get("start")
    if start is not None:
        item.start = PointMm.parse(start, f"{name}.start").to_vector()

    end = values.get("end")
    if end is not None:
        item.end = PointMm.parse(end, f"{name}.end").to_vector()

    line_type = values.get("line_type")
    if line_type is not None:
        item.type = _line_type(line_type, f"{name}.line_type")


def _new_line(values: Mapping[str, object]) -> SchematicLine:
    item = SchematicLine()
    item.type = SchematicLineType.SLT_WIRE
    _line(item, values, "item")

    for field in ("start", "end"):
        if values.get(field) is None:
            raise ValueError(f"item requires {field}")

    return item


def _junction(item: Junction, values: Mapping[str, object], name: str) -> None:
    position = _position(values, name)
    if position is not None:
        item.position = position.to_vector()

    diameter = values.get("diameter_mm")
    if diameter is not None:
        item.diameter = api_from_mm(number(diameter, f"{name}.diameter_mm"))


def _new_junction(values: Mapping[str, object]) -> Junction:
    item = Junction()
    _junction(item, values, "item")

    if values.get("position") is None:
        raise ValueError("item requires position")

    return item


def _no_connect(item: NoConnectMarker, values: Mapping[str, object], name: str) -> None:
    position = _position(values, name)
    if position is not None:
        item.position = position.to_vector()

    size = values.get("size_mm")
    if size is not None:
        item.size = api_from_mm(number(size, f"{name}.size_mm"))


def _new_no_connect(values: Mapping[str, object]) -> NoConnectMarker:
    item = NoConnectMarker()
    _no_connect(item, values, "item")

    if values.get("position") is None:
        raise ValueError("item requires position")

    return item


def _bus_entry(item: BusEntry, values: Mapping[str, object], name: str) -> None:
    position = _position(values, name)
    if position is not None:
        item.position = position.to_vector()

    offset = values.get("offset")
    if offset is not None:
        item.size = PointMm.parse(offset, f"{name}.offset").to_vector()

    entry_type = values.get("entry_type")
    if entry_type is not None:
        item.type = enum_converter(BusEntryType)(entry_type, f"{name}.entry_type")


def _new_bus_entry(values: Mapping[str, object]) -> BusEntry:
    item = BusEntry()
    item.type = BusEntryType.BET_WIRE_TO_BUS
    _bus_entry(item, values, "item")

    for field in ("position", "offset"):
        if values.get(field) is None:
            raise ValueError(f"item requires {field}")

    return item


def _text(item: SchematicText, values: Mapping[str, object], name: str) -> None:
    value = values.get("value")
    if value is not None:
        item.value = text(value, f"{name}.value")

    position = _position(values, name)
    if position is not None:
        item.position = position.to_vector()

    size = values.get("size")
    if size is not None:
        item.text.attributes.size = SizeMm.parse(size, f"{name}.size").to_vector()


def _new_text(values: Mapping[str, object]) -> SchematicText:
    item = SchematicText()
    _text(item, values, "item")

    for field in ("value", "position"):
        if values.get(field) is None:
            raise ValueError(f"item requires {field}")

    return item


def _text_box(item: SchematicTextBox, values: Mapping[str, object], name: str) -> None:
    value = values.get("value")
    if value is not None:
        item.value = text(value, f"{name}.value")

    top_left = values.get("top_left")
    if top_left is not None:
        item.top_left = PointMm.parse(top_left, f"{name}.top_left").to_vector()

    bottom_right = values.get("bottom_right")
    if bottom_right is not None:
        item.bottom_right = PointMm.parse(
            bottom_right, f"{name}.bottom_right"
        ).to_vector()


def _new_text_box(values: Mapping[str, object]) -> SchematicTextBox:
    item = SchematicTextBox()
    _text_box(item, values, "item")

    for field in ("value", "top_left", "bottom_right"):
        if values.get(field) is None:
            raise ValueError(f"item requires {field}")

    return item


def _label(item: BaseLabel, values: Mapping[str, object], name: str) -> None:
    value = values.get("text")
    if value is not None:
        item.text.value = text(value, f"{name}.text")

    position = _position(values, name)
    if position is not None:
        item.position = position.to_vector()

    spin_style = values.get("spin_style")
    if spin_style is not None:
        item.spin_style = enum_converter(SchematicLabelSpinStyle)(
            spin_style, f"{name}.spin_style"
        )

    shape = values.get("shape")
    if shape is not None:
        if not isinstance(item, ShapeLabel):
            raise ValueError(f"{name}.shape does not apply to local labels")

        item.shape = enum_converter(SchematicLabelShape)(shape, f"{name}.shape")


def _require_label_fields(values: Mapping[str, object]) -> None:
    for field in ("text", "position"):
        if values.get(field) is None:
            raise ValueError(f"item requires {field}")


def _new_local_label(values: Mapping[str, object]) -> SchematicItem:
    item = LocalLabel()
    _label(item, values, "item")
    _require_label_fields(values)

    return item


def _shaped_label_builder(
    label_type: type[ShapeLabel],
) -> Callable[[Mapping[str, object]], SchematicItem]:
    def build(values: Mapping[str, object]) -> SchematicItem:
        item = label_type()
        item.shape = SchematicLabelShape.SLSH_INPUT
        _label(item, values, "item")
        _require_label_fields(values)

        return item

    return build


_BUILDERS: Mapping[str, Callable[[Mapping[str, object]], SchematicItem]] = {
    "line": _new_line,
    "junction": _new_junction,
    "no_connect": _new_no_connect,
    "bus_entry": _new_bus_entry,
    "text": _new_text,
    "text_box": _new_text_box,
    "label": _new_local_label,
    "global_label": _shaped_label_builder(GlobalLabel),
    "hierarchical_label": _shaped_label_builder(HierarchicalLabel),
    "directive_label": _shaped_label_builder(DirectiveLabel),
}

_UPDATERS: Mapping[str, Callable[[Any, Mapping[str, object], str], None]] = {
    "line": _line,
    "junction": _junction,
    "no_connect": _no_connect,
    "bus_entry": _bus_entry,
    "text": _text,
    "text_box": _text_box,
    "label": _label,
    "global_label": _label,
    "hierarchical_label": _label,
    "directive_label": _label,
}
