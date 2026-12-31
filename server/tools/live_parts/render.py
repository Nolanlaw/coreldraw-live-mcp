# Modified for the CorelDRAW 2019 local fork; see CHANGELOG.md.
"""Bound exports and previews with verified file publication."""
from __future__ import annotations

import hashlib
import inspect
import os
import tempfile
from pathlib import Path

from core.contracts import PDFOptions
from tools import export as export_tools
from .common import (
    ToolResult, _data_root, _error, _file_receipt, _publish_copy, _validated_destination, get_journal, session_manager,
)


def _bound_export(helper, session_id, doc, path, **kwargs):
    parameters = inspect.signature(helper).parameters
    if "doc" in parameters:
        kwargs["doc"] = doc
    if "page" in parameters:
        kwargs["page"] = session_manager._resolve_page(session_manager.get(session_id), doc)
    return helper(str(path), **kwargs)


def render_preview(
    session_id: str,
    destination_path: str | None = None,
    width_px: int = 800,
    overwrite: bool = False,
    request_id: str | None = None,
    include_vector: bool = False,
) -> ToolResult:
    """Render the attached document page to a PNG without saving or changing the CDR file."""
    try:
        if destination_path is None:
            root = _data_root()
            import uuid
            destination_path = str(root / 'process' / (uuid.uuid4().hex + '.png'))
        path = _validated_destination(
            destination_path,
            suffixes={".png"},
            overwrite=overwrite,
        )

        def _preview(doc):
            result = _bound_export(export_tools.export_preview_png, session_id, doc, path, width_px=width_px)
            if not result.success:
                raise RuntimeError(result.error or "Preview export failed")
            receipt = _file_receipt(path)
            if include_vector:
                vector_path = path.with_suffix('.svg')
                if vector_path.exists() and not overwrite:
                    raise FileExistsError(vector_path)
                vector = _bound_export(export_tools.export_svg, session_id, doc, vector_path)
                if not vector.success:
                    raise RuntimeError(vector.error or 'Native vector snapshot failed')
                receipt['vector'] = _file_receipt(vector_path)
                receipt['vector']['provenance'] = 'native_export_after_confirmed_batch'
            return {**(result.data or {}), **receipt}

        payload = session_manager.execute(
            session_id,
            _preview,
            mutation=False,
            timeout=None,
        )
        if payload["verification"]["before"] != payload["verification"]["after"]:
            raise RuntimeError("PREVIEW_CHANGED_NATIVE_STATE: inspect the document before continuing")
        if request_id:
            get_journal().attach_preview(request_id, payload["verification"]["after"], payload['result'])
        return ToolResult.ok("Rendered a preview of the live document", **payload)
    except Exception as exc:
        return _error(exc, "PREVIEW_FAILED")


def view_document(session_id: str, width_px: int = 1000, region_mm: dict[str, float] | None = None):
    """Return a bound page as MCP PNG content plus readback metadata; no CDR save.

    Adapted from Anhfurev/coreldraw-mcp's Apache-2.0 inline-image approach.
    Target binding, export and unchanged-state verification use this bridge.
    """
    import base64
    from mcp.types import ImageContent, TextContent

    if not 256 <= width_px <= 2400:
        raise ValueError("width_px must be between 256 and 2400")

    def capture(doc,before):
        output = _data_root()
        output.mkdir(parents=True, exist_ok=True)
        descriptor, filename = tempfile.mkstemp(prefix=".view-", suffix=".png", dir=output)
        os.close(descriptor)
        path = Path(filename)
        try:
            result = _bound_export(export_tools.export_preview_png, session_id, doc, path,
                                   width_px=width_px, region_mm=region_mm)
            if not result.success:
                raise RuntimeError(result.error or "Native preview export failed")
            data = path.read_bytes()
            if not data.startswith(b"\x89PNG\r\n\x1a\n"):
                raise RuntimeError("Native preview is not a PNG")
            return {"image_bytes": data, "image_sha256": hashlib.sha256(data).hexdigest(),
                    "dimensions": {key: value for key, value in (result.data or {}).items()
                                   if key in {"actual_width_px", "actual_height_px", "dpi", "region_mm"}}}
        finally:
            path.unlink(missing_ok=True)

    def verify_unchanged(doc,before,after,result):
        import json
        from core.verification import differences
        changed=differences(before,after)
        if changed:
            raise RuntimeError('PREVIEW_CHANGED_NATIVE_STATE: '+json.dumps(changed,ensure_ascii=False))
        return result
    payload = session_manager.execute(session_id, capture, mutation=False,
        with_before_snapshot=True,postflight=verify_unchanged)
    data = payload["result"].pop("image_bytes")
    metadata = ToolResult.ok("Verified bound page preview", **payload)
    return [TextContent(type="text", text=metadata.model_dump_json()),
            ImageContent(type="image", data=base64.b64encode(data).decode("ascii"), mimeType="image/png")]


def export_document(
    session_id: str,
    format: str,
    destination_path: str,
    dpi: int = 300,
    overwrite: bool = False,
    pdf_options: PDFOptions | None = None,
) -> ToolResult:
    """Export the attached document as pdf, dxf, svg, png, or jpeg without changing its CDR path."""
    try:
        fmt = format.strip().lower()
        allowed = {"pdf", "dxf", "svg", "png", "jpeg", "jpg"}
        if fmt not in allowed:
            raise ValueError(f"Unsupported export format: {fmt}")
        if pdf_options is not None and fmt!='pdf':raise ValueError('pdf_options requires PDF output')
        validated_pdf=PDFOptions.model_validate(pdf_options or {}).model_dump()
        expected_suffix = ".jpg" if fmt == "jpg" else f".{fmt}"
        accepted_suffixes = {expected_suffix}
        if fmt in {"jpeg", "jpg"}:
            accepted_suffixes = {".jpg", ".jpeg"}
        destination = _validated_destination(
            destination_path,
            suffixes=accepted_suffixes,
            overwrite=overwrite,
        )
        destination.parent.mkdir(parents=True, exist_ok=True)
        descriptor, filename = tempfile.mkstemp(dir=destination.parent, prefix=".export-", suffix=destination.suffix)
        os.close(descriptor)
        path = Path(filename)

        def _export(doc):
            if fmt == "pdf":
                return export_tools.export_pdf_document(doc,str(path),**validated_pdf)
            elif fmt == "dxf":
                result = _bound_export(export_tools.export_dxf, session_id, doc, path)
            elif fmt == "svg":
                result = _bound_export(export_tools.export_svg, session_id, doc, path)
            elif fmt == "png":
                result = _bound_export(export_tools.export_png, session_id, doc, path, dpi=dpi)
            else:
                result = _bound_export(export_tools.export_jpeg, session_id, doc, path, dpi=dpi)
            if not result.success:
                raise RuntimeError(result.error or f"{fmt} export failed")
            return result.data or {"path": str(path), "format": fmt}

        try:
            payload = session_manager.execute(session_id, _export, mutation=False, timeout=None)
            if payload["verification"]["before"] != payload["verification"]["after"]:
                raise RuntimeError("EXPORT_CHANGED_NATIVE_STATE: inspect the document before continuing")
            result = payload["result"]
            # Legacy path-only adapters may acknowledge a non-overwriting request
            # without producing an artifact. Never publish an empty placeholder.
            if not overwrite and result == {"path": str(path)} and path.stat().st_size == 0:
                result.update(path=str(destination), published=False)
            else:
                receipt = _file_receipt(path)
                if result.get("file_size", receipt["bytes"]) != receipt["bytes"]:
                    raise RuntimeError("Export size differs from the verified artifact")
                if result.get("sha256", receipt["sha256"]) != receipt["sha256"]:
                    raise RuntimeError("Export hash differs from the verified artifact")
                _publish_copy(path, destination, overwrite=overwrite)
                result.update(receipt, path=str(destination))
        finally:
            path.unlink(missing_ok=True)
        return ToolResult.ok(f"Exported the live document as {fmt}", **payload)
    except Exception as exc:
        return _error(exc, "EXPORT_FAILED")
