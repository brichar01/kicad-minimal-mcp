"""Schematic export tools."""

from __future__ import annotations

from typing import Any

from kipy import KiCad
from kipy.common_types import JobResult
from kipy.proto.common.types import jobs_pb2
from kipy.schematic_jobs import BOMFieldSettings

from kicad_minimal_mcp.app import mcp
from kicad_minimal_mcp.documents import document_to_dict, find_schematic_document
from kicad_minimal_mcp.results import Payload, Status, ToolResult
from kicad_minimal_mcp.schematic.editor import schematic_editor
from kicad_minimal_mcp.tools.runner import open_document, run_tool


def _job_payload(job: JobResult) -> Payload:
    return {
        "status": jobs_pb2.JobStatus.Name(job.status),
        "succeeded": job.succeeded,
        "output_paths": job.output_paths,
        "message": job.message,
    }


def _open_schematic(kicad: KiCad, result: ToolResult) -> Any:
    document = open_document(
        kicad,
        find_schematic_document,
        None,
        noun="schematic",
        unavailable_status=Status.SCHEMATIC_UNAVAILABLE,
    )
    result.connected = True
    result.body["document"] = document_to_dict(document)

    return schematic_editor(kicad, document)


@mcp.tool()
def export_schematic_pdf(
    output_file: str,
    property_popups: bool = False,
    hierarchical_links: bool = False,
    include_metadata: bool = True,
) -> dict[str, Any]:
    """Plot the open schematic to a single PDF file.

    ``output_file`` is the file to write; a relative path is resolved from the
    project directory. ``property_popups`` embeds object property menus,
    ``hierarchical_links`` turns hierarchical labels into links to the other
    sheets, and ``include_metadata`` copies the AUTHOR and SUBJECT text
    variables into the PDF properties.
    """
    result = ToolResult(
        body={"document": None, "output_file": output_file, "job": None}
    )

    def export(kicad: KiCad) -> None:
        schematic = _open_schematic(kicad, result)
        job = schematic.export_pdf(
            output_file,
            property_popups=property_popups,
            hierarchical_links=hierarchical_links,
            include_metadata=include_metadata,
        )
        result.body["job"] = _job_payload(job)

    return run_tool(result, export)


@mcp.tool()
def export_schematic_bom(
    output_file: str,
    preset_name: str | None = None,
    exclude_dnp: bool = False,
    group_symbols: bool = False,
    variant_name: str = "",
) -> dict[str, Any]:
    """Export the open schematic's bill of materials to a file.

    ``output_file`` is the file to write; a relative path is resolved from the
    project directory. ``preset_name`` selects a BOM field preset, either one of
    KiCad's built-in presets (``Default Editing``, ``Grouped By Value``,
    ``Grouped By Value and Footprint``, ``Attributes``) or a stored user preset;
    without it only the explicitly configured fields are exported.
    ``exclude_dnp`` leaves do-not-populate symbols out, ``group_symbols`` merges
    symbols whose grouping fields match into one row, and ``variant_name``
    selects a schematic variant instead of the default one.
    """
    result = ToolResult(
        body={
            "document": None,
            "output_file": output_file,
            "preset_name": preset_name,
            "job": None,
        }
    )

    def export(kicad: KiCad) -> None:
        field_settings = BOMFieldSettings()
        if preset_name is not None:
            field_settings.preset_name = preset_name

        schematic = _open_schematic(kicad, result)
        job = schematic.export_bom(
            output_file,
            field_settings=field_settings,
            exclude_dnp=exclude_dnp,
            group_symbols=group_symbols,
            variant_name=variant_name,
        )
        result.body["job"] = _job_payload(job)

    return run_tool(result, export)
