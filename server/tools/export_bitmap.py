# Modified for the CorelDRAW 2019 local fork; see CHANGELOG.md.
"""Raster, preview and batch."""

import os
from pathlib import Path
from core.coordinates import PageGeometry
from core.models import ToolResult
from tools.export_io import (
    _CDR_SVG, _CDR_PNG, _CDR_JPEG, _CDR_CURRENT_PAGE, _PDF_CURRENT_PAGE, _CDR_RGB_COLOR_IMAGE,
    _CDR_NORMAL_ANTIALIASING, _CDR_COMPRESSION_NONE, resolve_export_path, _page_size_mm, _page_export_area,
    _run_export, _write_export,
)
from tools.export_pdf_settings import _snapshot_pdf_settings, _restore_pdf_settings
from tools.export_vector import _basic_export, _dxf, _FilterFailed


def _bitmap(doc, page, path, fmt, dpi, *, width=0, transparent=False, quality=None, preview=False, region_mm=None):
    app = getattr(doc, "Application", None)
    page_w_mm, page_h_mm = _page_size_mm(doc, page)
    export_area = _page_export_area(app, doc, page)
    if region_mm is not None:
        from core.contracts import Bounds
        region = Bounds.model_validate(region_mm)
        if (region.x < 0 or region.y < 0 or region.x + region.width > page_w_mm + 0.001
                or region.y + region.height > page_h_mm + 0.001):
            raise ValueError("Preview region must lie within the bound page")
        geometry = PageGeometry.read(doc, page)
        left, top = geometry.point(region.x, region.y)
        export_area = app.CreateRect(left, top-region.height/geometry.factor,
                                     region.width/geometry.factor, region.height/geometry.factor)
        page_w_mm, page_h_mm = region.width, region.height
    if width > 0 and page_w_mm > 0:
        dpi = int(width / (page_w_mm / 25.4))
    if preview:
        dpi = max(1, min(dpi, 1200 if region_mm is not None else 300))
    elif fmt == "png":
        dpi = max(72, dpi)
    pixel_w = max(1, int(page_w_mm / 25.4 * dpi))
    pixel_h = max(1, int(page_h_mm / 25.4 * dpi))
    filter_id = _CDR_PNG if fmt == "png" else _CDR_JPEG

    def write(fresh):
        try:
            flt = doc.ExportBitmap(fresh, filter_id, _CDR_CURRENT_PAGE, _CDR_RGB_COLOR_IMAGE,
                                   pixel_w, pixel_h, dpi, dpi, _CDR_NORMAL_ANTIALIASING, False,
                                   transparent, True, False, _CDR_COMPRESSION_NONE, None, export_area)
            unapplied = []
            if quality is not None:
                try:
                    flt.JPEGQuality = quality
                    if flt.JPEGQuality != quality:
                        unapplied.append("quality")
                except Exception:
                    unapplied.append("quality")
            if flt is not None:
                flt.Finish()
            return {"unapplied_settings": unapplied, "fallback": False}
        except Exception as exc:
            raise _FilterFailed(str(exc)) from exc

    try:
        result = _write_export(doc, path, fmt, write)
    except _FilterFailed as exc:
        if preview:
            from core.blank_preview import render_empty_page
            # The blank-page renderer creates its own temporary document.
            blank = render_empty_page(doc, lambda: export_preview_png(
                path, width_px=width, region_mm=region_mm, doc=app.ActiveDocument))
            if blank is not None:
                return {**blank, "fallback": True, "fallback_used": True, "degraded": True}
            if region_mm is not None:
                raise RuntimeError("Native region preview failed, refusing a full-page substitute") from exc
        result = _basic_export(doc, path, fmt, filter_id)
        result.update(fallback=True, unapplied_settings=["dpi", "dimensions",
                      "quality" if quality is not None else "background_transparent"])

    fallback = result["fallback"]
    actual_w, actual_h = result.get("width_px"), result.get("height_px")
    result.update(requested_dpi=dpi, dpi=None if fallback else dpi,
                  requested_width_px=width or pixel_w, requested_height_px=pixel_h,
                  actual_width_px=actual_w, actual_height_px=actual_h,
                  fallback_used=fallback, degraded=bool(result["unapplied_settings"]))
    if quality is not None:
        result.update(requested_quality=quality, quality=None if "quality" in result["unapplied_settings"] else quality)
    else:
        result["background_transparent"] = None if fallback else transparent
    if preview:
        result["region_mm"] = region_mm
    return result


def export_png(path: str, dpi: int = 300, width: int = 0, background_transparent: bool = False,
               *, doc=None, page=None) -> ToolResult:
    """Export PNG with DPI, width, and transparency options."""
    return _run_export(doc, page, lambda bound, target: _bitmap(
        bound, target, path, "png", dpi, width=width, transparent=background_transparent))


def export_jpeg(path: str, quality: int = 85, dpi: int = 300, *, doc=None, page=None) -> ToolResult:
    """Export JPEG with quality and resolution options."""
    return _run_export(doc, page, lambda bound, target: _bitmap(
        bound, target, path, "jpeg", dpi, quality=quality))


def export_preview_png(path: str, width: int = 800, width_px: int = 0, region_mm: dict | None = None,
                       *, doc=None, page=None) -> ToolResult:
    """Export a PNG preview and read its actual dimensions from IHDR."""
    return _run_export(doc, page, lambda bound, target: _bitmap(
        bound, target, path, "png", 72, width=width_px if width_px > 0 else width,
        preview=True, region_mm=region_mm))


def batch_export(pages: str, format: str, output_dir: str, *, doc=None, page=None) -> ToolResult:
    """Export a page list, range, or all. An explicit page restricts the selection."""
    fmt = format.lower()

    def batch(bound, target):
        candidates = [target] if page is not None else list(bound.Pages)
        if pages.strip().lower() == "all":
            selected = candidates
        elif "-" in pages:
            start, end = [int(p.strip()) for p in pages.split("-")]
            selected = [p for p in candidates if start <= p.Index <= end]
        else:
            indices = {int(p.strip()) for p in pages.split(",") if p.strip()}
            selected = [p for p in candidates if p.Index in indices]

        results = []
        base = Path(getattr(bound, "FileName", "") or "Untitled").stem
        settings = bound.PDFSettings if fmt == "pdf" else None
        before = _snapshot_pdf_settings(settings, {"PublishRange", "PageRange"}) if settings is not None else None
        try:
            for current in selected:
                path = resolve_export_path(os.path.join(output_dir, f"{base}_p{current.Index}.{fmt}"))
                try:
                    current.Activate()
                    if fmt == "pdf":
                        settings.PublishRange = _PDF_CURRENT_PAGE
                        settings.PageRange = str(current.Index)
                        if settings.PublishRange != _PDF_CURRENT_PAGE or settings.PageRange != str(current.Index):
                            raise RuntimeError("PDF page selection was not applied")
                        receipt = _write_export(bound, path, "pdf", bound.PublishToPDF)
                    elif fmt == "dxf":
                        receipt = _dxf(bound, path, "R14", "", False)
                    elif fmt == "png":
                        receipt = _bitmap(bound, current, path, "png", 150)
                    elif fmt == "svg":
                        receipt = _basic_export(bound, path, "svg", _CDR_SVG)
                    else:
                        raise ValueError(f"Unsupported export format: {fmt}")
                    results.append({"page": current.Index, "status": "success", **receipt})
                except Exception as exc:
                    results.append({"page": current.Index, "path": path, "status": "failed", "error": str(exc)})
        finally:
            if before is not None:
                _restore_pdf_settings(settings, before)
        return {"format": fmt, "total": len(results), "results": results}

    return _run_export(doc, page, batch, batch=True)
