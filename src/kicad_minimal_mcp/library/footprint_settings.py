"""Reading and writing the settings a footprint file keeps for itself.

A footprint's mounting style and its solder mask expansion are attributes of the
footprint, not of any child item. KiCad 11 exposes neither through the IPC item
commands: the footprint editor's default container is the footprint, and a
whole-footprint update is refused there. They are the top-level ``(attr ...)``
and ``(solder_mask_margin ...)`` forms of the ``.kicad_mod`` file, so they are
written there instead, alongside the ``(model ...)`` blocks.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from kicad_minimal_mcp.library import sexpr
from kicad_minimal_mcp.library.models import footprint_span
from kicad_minimal_mcp.results import Payload

MOUNTING_STYLES = {
    "smd": "smd",
    "through_hole": "through_hole",
    "through-hole": "through_hole",
    "tht": "through_hole",
    "unspecified": None,
    "unknown": None,
}
"""The names a caller may give for a footprint's mounting style."""


@dataclass(frozen=True)
class FootprintSettings:
    """The settings a footprint file carries about itself."""

    mounting_style: str | None = None
    other_attributes: list[str] = field(default_factory=list)
    solder_mask_margin_mm: float | None = None

    def to_payload(self) -> Payload:
        return {
            "mounting_style": self.mounting_style,
            "other_attributes": list(self.other_attributes),
            "solder_mask_margin_mm": self.solder_mask_margin_mm,
        }


def normalise_mounting_style(name: str) -> str | None:
    """Return the file token for a caller's mounting style name.

    ``unspecified`` and ``unknown`` return ``None``: the file carries no
    mounting token then.
    """
    key = name.strip().lower()

    if key not in MOUNTING_STYLES:
        raise ValueError(
            f"unknown mounting style {name!r}; expected one of "
            + ", ".join(sorted(MOUNTING_STYLES))
        )

    return MOUNTING_STYLES[key]


def _atom_values(text: str, form: sexpr.Span) -> list[str]:
    """Return the atoms of a form, skipping its head."""
    return [
        child.value for child in sexpr.children(text, form) if child.kind == "atom"
    ][1:]


def _settings_forms(
    text: str, root: sexpr.Span
) -> tuple[sexpr.Span | None, sexpr.Span | None]:
    """Return the ``attr`` and ``solder_mask_margin`` forms of a footprint."""
    attr = None
    margin = None

    for child in sexpr.child_lists(text, root):
        head = sexpr.head(text, child.span)

        if head == "attr":
            attr = child.span
        elif head == "solder_mask_margin":
            margin = child.span

    return attr, margin


def read_settings(text: str, name: str | None = None) -> FootprintSettings:
    """Return the mounting style and mask expansion of the footprint in ``text``."""
    root = footprint_span(text, name)
    attr, margin = _settings_forms(text, root)
    mounting_style = None
    other: list[str] = []

    if attr is not None:
        for token in _atom_values(text, attr):
            if token in ("smd", "through_hole"):
                mounting_style = token
            else:
                other.append(token)

    margin_mm = None

    if margin is not None:
        values = _atom_values(text, margin)

        if values:
            margin_mm = float(values[0])

    return FootprintSettings(
        mounting_style=mounting_style,
        other_attributes=other,
        solder_mask_margin_mm=margin_mm,
    )


def _indent_at(text: str, form: sexpr.Span) -> str:
    line_start = text.rfind("\n", 0, form.start) + 1
    return text[line_start : form.start]


def _insert_after(text: str, anchor: sexpr.Span, block: str) -> str:
    """Insert ``block`` after the line that holds ``anchor``."""
    end = anchor.end

    if text.startswith("\r\n", end):
        end += 2
    elif text.startswith("\n", end):
        end += 1

    return f"{text[:end]}{block}\n{text[end:]}"


def write_settings(
    text: str,
    settings: FootprintSettings,
    name: str | None = None,
) -> str:
    """Replace the footprint's settings forms with ``settings``."""
    root = footprint_span(text, name)
    attr, margin = _settings_forms(text, root)
    remove = sorted(
        (form for form in (attr, margin) if form is not None),
        key=lambda form: form.start,
    )
    trimmed = sexpr.remove_children(text, root, remove) if remove else text

    target = footprint_span(trimmed, name)
    blocks: list[str] = []

    if settings.mounting_style is not None or settings.other_attributes:
        tokens = [
            token
            for token in [settings.mounting_style, *settings.other_attributes]
            if token
        ]
        blocks.append(f"(attr {' '.join(tokens)})")

    if settings.solder_mask_margin_mm is not None:
        blocks.append(
            f"(solder_mask_margin {sexpr.number(settings.solder_mask_margin_mm)})"
        )

    if not blocks:
        return trimmed

    parent_indent = _indent_at(trimmed, target)
    anchor = next(
        (
            child.span
            for child in sexpr.child_lists(trimmed, target)
            if sexpr.head(trimmed, child.span) == "layer"
        ),
        None,
    )

    if anchor is None:
        child_indent = parent_indent + sexpr.TAB
        block = "\n".join(f"{child_indent}{line}" for line in blocks)
        return sexpr.append_child(trimmed, target, block, parent_indent)

    indent = _indent_at(trimmed, anchor)
    block = "\n".join(f"{indent}{line}" for line in blocks)

    return _insert_after(trimmed, anchor, block)
