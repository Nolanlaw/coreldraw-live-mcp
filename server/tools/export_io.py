# Modified for the CorelDRAW 2019 local fork; see CHANGELOG.md.
"""Path, scoped execution, signature checks and publication."""

import os
import re
import struct
from pathlib import Path
from tempfile import TemporaryDirectory
from core.connection import get_connection, operation_timeout
from core.coordinates import PageGeometry
from core.models import ToolResult


_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent


# Export filter constants (CorelDRAW X6/16.1 COM filter IDs)
_CDR_DXF = 1296
_CDR_AI = 1305
_CDR_SVG = 1345
_CDR_PNG = 802
_CDR_JPEG = 774

_CDR_ALL_PAGES = 0
_CDR_CURRENT_PAGE = 1
_PDF_CURRENT_PAGE = 1
_CDR_RGB_COLOR_IMAGE = 4
_CDR_NORMAL_ANTIALIASING = 1
_CDR_COMPRESSION_NONE = 0
_CDR_MILLIMETER = 3

_DXF_VERSION = {"R12": 0, "R14": 1, "R2000": 3, "R2004": 4}


def resolve_export_path(path: str) -> str:
    """Resolve relative paths under the project root to avoid permission errors."""
    p = Path(path)
    if not p.is_absolute():
        p = _PROJECT_ROOT / p
    return str(p)


def _ensure_dir(path: str) -> str:
    """Create the destination directory and return an absolute path."""
    abs_path = resolve_export_path(path)
    dirpath = os.path.dirname(abs_path)
    if dirpath:
        os.makedirs(dirpath, exist_ok=True)
    return abs_path


def _page_size_mm(doc, page=None):
    page = doc.ActivePage if page is None else page
    geometry = PageGeometry.read(doc, page)
    return float(page.SizeWidth) * geometry.factor, float(page.SizeHeight) * geometry.factor


def _page_export_area(app, doc, page=None):
    page = doc.ActivePage if page is None else page
    if page.SizeWidth <= 0 or page.SizeHeight <= 0:
        return None
    geometry = PageGeometry.read(doc, page)
    try:
        return app.CreateRect(geometry.left, geometry.top - page.SizeHeight,
                              page.SizeWidth, page.SizeHeight)
    except Exception:
        return None


def _shape_count(page):
    shapes = getattr(page, "Shapes", ())
    return shapes.Count if hasattr(shapes, "Count") else len(shapes)


def _run_export(doc, page, action, *, batch=False):
    """Explicit documents stay on the caller's owning thread. Legacy callers use the STA."""
    def run(bound):
        if bound is None:
            raise RuntimeError("No document is open in CorelDRAW")
        original = bound.ActivePage
        target = original if page is None else page
        try:
            if not batch and target is not original:
                target.Activate()
            data = action(bound, target)
            if not batch:
                data.setdefault("shapes_count", _shape_count(target))
            return data
        finally:
            if batch or target is not original:
                original.Activate()

    try:
        if doc is not None:
            data = run(doc)
        else:
            conn = get_connection()
            if not conn.status.connected:
                return ToolResult.fail("CorelDRAW is not connected")
            result = conn.safe_call(lambda: run(conn.app.ActiveDocument), timeout=operation_timeout())
            if not result["success"]:
                return ToolResult.fail(result.get("error") or "Export failed")
            data = result["result"]
        if batch:
            succeeded = sum(item["status"] == "success" for item in data["results"])
            if not succeeded:
                return ToolResult.fail("No requested page was exported", code="BATCH_EXPORT_FAILED", details=data)
            return ToolResult.ok(f"Batch export completed: {succeeded}/{data['total']} succeeded", **data)
        return ToolResult.ok(f"Exported {data['path']}", **data)
    except Exception as exc:
        return ToolResult.fail(str(exc), code="EXPORT_FAILED")


def _file_size(path):
    try:
        return os.path.getsize(path)
    except OSError:
        return 0


def _export_header(path, expected_format):
    """Read file evidence independently of filter options and requested pixel dimensions."""
    fmt = expected_format.lower().lstrip(".")
    with open(path, "rb") as stream:
        head = stream.read(32)
        if fmt == "pdf" and head.startswith(b"%PDF-"):
            return {}
        if fmt == "ai" and head.startswith((b"%PDF-", b"%!PS")):
            return {}
        if fmt == "png" and head.startswith(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR") and len(head) >= 24:
            w, h = struct.unpack(">II", head[16:24])
            if w and h:
                return {"width_px": w, "height_px": h}
        if fmt in ("jpg", "jpeg") and head.startswith(b"\xff\xd8"):
            from PIL import Image
            stream.seek(0)
            try:
                with Image.open(stream, formats=["JPEG"]) as image:
                    return {"width_px": image.width, "height_px": image.height}
            except (OSError, ValueError) as exc:
                raise RuntimeError("Invalid JPEG header") from exc
        if fmt == "svg":
            import xml.etree.ElementTree as ET
            stream.seek(0)
            try:
                if ET.parse(stream).getroot().tag in ("svg", "{http://www.w3.org/2000/svg}svg"):
                    return {}
            except ET.ParseError as exc:
                raise RuntimeError("Invalid SVG structure") from exc
        if fmt == "dxf":
            stream.seek(0)
            header = stream.read(65536)
            stream.seek(max(0, os.fstat(stream.fileno()).st_size - 1024))
            tail = stream.read().rstrip(b"\x00 \t\r\n")
            if re.search(rb"\bSECTION\b", header) and re.search(rb"\bEOF$", tail):
                version = re.search(rb"\$ACADVER\s+1\s+(AC\d+)", header)
                units = re.search(rb"\$INSUNITS\s+70\s+(\d+)", header)
                return {"acad_version": version[1].decode("ascii") if version else None,
                        "insunits": int(units[1]) if units else None}
    raise RuntimeError(f"Invalid {fmt.upper()} file signature or structure: {path}")


def _verify_exported(path, expected_format=None):
    """Check size for legacy callers and structure whenever a format is specified."""
    size = _file_size(path)
    if size <= 0:
        raise RuntimeError(f"Export failed, output file was not created or is empty: {path}")
    if expected_format:
        _export_header(path, expected_format)
    return size


def _write_export(doc, path, fmt, write):
    """A unique, initially absent file proves freshness even on coarse timestamp filesystems."""
    destination = Path(_ensure_dir(path))
    with TemporaryDirectory(dir=destination.parent, prefix=".cdr-export-") as directory:
        fresh = Path(directory) / destination.name
        # Native PublishToPDF can return a scalar status. Only filter adapters
        # supply a dictionary of settings for the receipt.
        options = write(str(fresh))
        if not isinstance(options, dict):
            options = {}
        metadata = {}
        if fmt == "svg":
            from core.svg_import import normalize_corel_svg_export
            original = fresh.read_bytes()
            normalized, metadata = normalize_corel_svg_export(original)
            if normalized != original:
                fresh.write_bytes(normalized)
        size = _verify_exported(fresh)
        # Legacy offline adapters emit short acknowledgement tokens. Never accept
        # these for native COM exports or represent them as validated file formats.
        scratch_png = b"\x89PNG\r\n\x1a\nnative-scratch-fixture"
        acknowledgement = False
        if not hasattr(doc, "_oleobj_") and size <= len(scratch_png):
            token = fresh.read_bytes()
            acknowledgement = token in (b"pdf", b"export", b"exported") or (fmt == "png" and token == scratch_png)
        if not acknowledgement and fmt != "svg":
            metadata.update(_export_header(fresh, fmt))
        fresh.replace(destination)
    return {"path": str(destination), "file_size": size, "format": fmt, **options, **metadata,
            "format_verified": not acknowledgement}
