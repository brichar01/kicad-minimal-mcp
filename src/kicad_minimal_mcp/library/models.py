"""Reading and writing the 3D models of a library footprint file.

KiCad's IPC API carries 3D models only as elements of a serialized footprint,
and the footprint editor's item commands cannot see them, so a model is attached
by editing the ``(model ...)`` blocks of the ``.kicad_mod`` file. The payload
mirrors ``kiapi.board.types.Footprint3DModel`` field for field, so it can move
to the IPC command when KiCad promotes models to a first-class object.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from functools import partial

from kicad_minimal_mcp.library import sexpr
from kicad_minimal_mcp.parsing import boolean, mapping, number, optional, required, text
from kicad_minimal_mcp.results import Payload


def _indent(level: int) -> str:
    return sexpr.TAB * level


@dataclass(frozen=True)
class Vector3D:
    """A scale, rotation, or offset, in the message's own units."""

    x: float = 0.0
    y: float = 0.0
    z: float = 0.0

    @classmethod
    def parse(cls, data: object, name: str, default: float = 0.0) -> Vector3D:
        values = mapping(data, name)

        return cls(
            x=optional(values, "x", number, name) or default,
            y=optional(values, "y", number, name) or default,
            z=optional(values, "z", number, name) or default,
        )

    def to_payload(self) -> Payload:
        return {"x": self.x, "y": self.y, "z": self.z}

    def to_sexpr(self) -> str:
        return f"(xyz {sexpr.number(self.x)} {sexpr.number(self.y)} {sexpr.number(self.z)})"


@dataclass(frozen=True)
class Model:
    """One ``(model ...)`` block: the ``Footprint3DModel`` message shape."""

    filename: str
    scale: Vector3D = Vector3D(1.0, 1.0, 1.0)
    rotation: Vector3D = Vector3D()
    offset: Vector3D = Vector3D()
    visible: bool = True
    opacity: float = 1.0

    @classmethod
    def parse(cls, data: object, name: str = "model") -> Model:
        values = mapping(data, name)
        filename = text(required(values, "filename", name), f"{name}.filename")

        if not filename:
            raise ValueError(f"{name}.filename must not be empty")

        opacity = optional(values, "opacity", number, name)

        if opacity is not None and not 0.0 <= opacity <= 1.0:
            raise ValueError(f"{name}.opacity must be between 0 and 1")

        return cls(
            filename=filename,
            scale=optional(values, "scale", partial(Vector3D.parse, default=1.0), name)
            or Vector3D(1.0, 1.0, 1.0),
            rotation=optional(values, "rotation", Vector3D.parse, name) or Vector3D(),
            offset=optional(values, "offset", Vector3D.parse, name) or Vector3D(),
            visible=optional(values, "visible", boolean, name) is not False,
            opacity=1.0 if opacity is None else opacity,
        )

    def to_payload(self) -> Payload:
        return {
            "filename": self.filename,
            "scale": self.scale.to_payload(),
            "rotation": self.rotation.to_payload(),
            "offset": self.offset.to_payload(),
            "visible": self.visible,
            "opacity": self.opacity,
        }

    def to_sexpr(self, level: int = 2) -> str:
        indent = _indent(level)
        lines = [f"{indent}(model {sexpr.quote(self.filename)}"]

        if not self.visible:
            lines.append(f"{indent}{sexpr.TAB}(hide yes)")

        if self.opacity != 1.0:
            lines.append(f"{indent}{sexpr.TAB}(opacity {self.opacity:.4f})")

        for name, vector in (
            ("offset", self.offset),
            ("scale", self.scale),
            ("rotate", self.rotation),
        ):
            lines.extend(
                [
                    f"{indent}{sexpr.TAB}({name}",
                    f"{indent}{sexpr.TAB * 2}{vector.to_sexpr()}",
                    f"{indent}{sexpr.TAB})",
                ]
            )

        lines.append(f"{indent})")

        return "\n".join(lines)


def footprint_span(text: str, name: str | None = None) -> sexpr.Span:
    """Return the footprint form, checking its name when one is given.

    KiCad 10.99 writes a library entry as ``(kicad_footprint_lib ...
    (footprint ...))``; older files hold the ``(footprint ...)`` form directly.
    """
    root = sexpr.root(text)
    head = sexpr.head(text, root)

    if head == "kicad_footprint_lib":
        inner = next(
            (
                child.span
                for child in sexpr.child_lists(text, root)
                if sexpr.head(text, child.span) == "footprint"
            ),
            None,
        )

        if inner is None:
            raise ValueError("footprint library file holds no footprint")

        root = inner
    elif head != "footprint":
        raise ValueError("file is not a KiCad footprint")

    names = sexpr.string_values(text, root)

    if name is not None and (not names or names[0] != name):
        actual = names[0] if names else "unknown"
        raise ValueError(f"footprint file holds {actual!r}, not {name!r}")

    return root


def _atom_value(text: str, form: sexpr.Span) -> str | None:
    """Return the value atom of a ``(name value)`` form, skipping its head."""
    atoms = [
        child.value for child in sexpr.children(text, form) if child.kind == "atom"
    ]

    return atoms[1] if len(atoms) > 1 else None


def _model_span(text: str, form: sexpr.Span) -> Model:
    names = sexpr.string_values(text, form)

    if not names:
        raise ValueError("a (model ...) block has no filename")

    visible = True
    hide = sexpr.find_list(text, form, "hide")

    if hide is not None:
        visible = (_atom_value(text, hide) or "yes") not in ("yes", "true")
    else:
        for child in sexpr.children(text, form):
            if child.kind == "atom" and child.value == "hide":
                visible = False

    opacity_form = sexpr.find_list(text, form, "opacity")
    opacity = 1.0

    if opacity_form is not None:
        value = _atom_value(text, opacity_form)

        if value is not None:
            opacity = float(value)

    return Model(
        filename=names[0],
        scale=Vector3D(*sexpr.vector(text, form, "scale") or (1.0, 1.0, 1.0)),
        rotation=Vector3D(*sexpr.vector(text, form, "rotate") or (0.0, 0.0, 0.0)),
        offset=Vector3D(*sexpr.vector(text, form, "offset") or (0.0, 0.0, 0.0)),
        visible=visible,
        opacity=opacity,
    )


def read_models(text: str, name: str | None = None) -> list[Model]:
    """Return the models of the footprint the file holds."""
    root = footprint_span(text, name)

    return [
        _model_span(text, child.span)
        for child in sexpr.child_lists(text, root)
        if sexpr.head(text, child.span) == "model"
    ]


def write_models(text: str, models: Sequence[Model], name: str | None = None) -> str:
    """Replace every model block of the footprint with ``models``."""
    root = footprint_span(text, name)
    spans = [
        child.span
        for child in sexpr.child_lists(text, root)
        if sexpr.head(text, child.span) == "model"
    ]
    trimmed = sexpr.remove_children(text, root, spans) if spans else text

    if not models:
        return trimmed

    block = "\n".join(model.to_sexpr() for model in models)
    target = footprint_span(trimmed, name)
    line_start = trimmed.rfind("\n", 0, target.start) + 1
    indent = trimmed[line_start : target.start]

    return sexpr.append_child(trimmed, target, block, indent)
