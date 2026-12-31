"""Settings, checks and report assembly."""
from __future__ import annotations
import collections
import typing
from core.preflight_inputs import (
    _is_finite_number, _json_numbers, _validate_expected_page_mm, _validate_tolerance_mm,
    _validate_min_bitmap_dpi, _validate_font_probe, _collect_shapes,
)
from core.preflight_page import _check_page_dimensions
from core.preflight_text import _check_text_overflow
from core.preflight_fonts import _check_fonts_and_glyphs
from core.preflight_raster import _check_bitmaps
from core.preflight_ink import _check_color_inventory, _check_bleed, _check_lines


def _snapshot_shapes(document):
    pages = document["pages"]
    if not pages:
        raise ValueError("A complete semantic document needs at least one page")
    all_shapes: list[dict[str, typing.Any]] = []
    for idx, page in enumerate(pages):
        if not isinstance(page, dict) or not isinstance(page.get("shapes"), list):
            raise ValueError("Every semantic page must include its complete shapes list")
        page_num = page.get("page") or page.get("index") or (idx + 1)
        shapes_in_page = page.get("shapes") or []
        if isinstance(shapes_in_page, list):
            all_shapes.extend(_collect_shapes(shapes_in_page, page_num))

    truncated = [p.get("page") or p.get("index") or i for i, p in enumerate(pages, 1) if p.get("truncated")]
    snapshot_complete = not truncated and not document.get("truncated")
    all_findings: list[dict[str, typing.Any]] = []
    if not snapshot_complete:
        all_findings.append({"level": "incomplete", "code": "SNAPSHOT_TRUNCATED", "pages": truncated,
                             "message": "Snapshot is truncated. Some objects were not inspected."})
    return pages, all_shapes, snapshot_complete, all_findings


def _report(pages, all_shapes, snapshot_complete, checks, all_findings):
    checks_status = {name: check["status"] for name, check in checks.items()}

    finding_counts: dict[str, int] = collections.defaultdict(int)
    for f in all_findings:
        level = f.get("level", "info")
        finding_counts[level] += 1

    if finding_counts["error"] > 0 or any(st == "fail" for st in checks_status.values()):
        overall_status = "fail"
    elif finding_counts["incomplete"] > 0 or any(st == "incomplete" for st in checks_status.values()):
        overall_status = "incomplete"
    else:
        overall_status = "pass"

    return _json_numbers({
        "format": "coreldraw_production_preflight_v1",
        "status": overall_status,
        "snapshot_complete": snapshot_complete,
        "summary": {
            "snapshot_complete": snapshot_complete,
            "total_pages": len(pages),
            "total_shapes": len(all_shapes),
            "findings_count": {
                "error": finding_counts["error"],
                "warning": finding_counts["warning"],
                "incomplete": finding_counts["incomplete"],
                "info": finding_counts["info"],
                "total": len(all_findings),
            },
            "checks_status": checks_status,
        },
        "checks": checks,
        "findings": all_findings,
    })


def assess_document(
    document: dict[str, typing.Any],
    *,
    expected_page_mm: tuple[float, float] | list[float] | dict[str, float] | None = None,
    min_bitmap_dpi: float | None = None,
    font_probe: typing.Callable[[str, str], dict[str, typing.Any]] | None = None,
    tolerance_mm: float = 0.01,
    min_line_width_mm: float | None = None,
    forbid_white_overprint: bool = False,
    max_total_ink_pct: float | None = None,
    expected_bleed_mm: float | None = None,
    strict_font_substitution: bool = False,
) -> dict[str, typing.Any]:
    """Assess a semantic document snapshot against production preflight rules.

    Parameters
    ----------
    document : dict
        A complete semantic_document snapshot with a 'pages' list.
    expected_page_mm : tuple | list | dict | None, optional
        Target page width and height in millimeters. Validated to be positive finite numbers.
    min_bitmap_dpi : float | None, optional
        Minimum acceptable effective resolution for all bitmaps in the document.
    font_probe : callable | None, optional
        Probe callback taking (font: str, text: str) -> dict with 'resolved_font', 'missing_glyphs'.
    tolerance_mm : float, default 0.01
        Permissible geometric dimension difference in millimeters.
    min_line_width_mm, max_total_ink_pct, expected_bleed_mm : optional float
        Minimum positive stroke, maximum process ink coverage and bleed per edge.
    forbid_white_overprint, strict_font_substitution : bool
        Fail on white overprint or substitutions without probe approval.

    Returns
    -------
    dict
        JSON-serializable summary of preflight checks, findings, and overall status
        ('pass', 'fail', or 'incomplete').
    """
    if not isinstance(document, dict):
        raise TypeError(f"document must be a dict, got {type(document).__name__}")
    if "pages" not in document or not isinstance(document["pages"], list):
        raise ValueError("document must contain a 'pages' list")

    norm_expected_page = _validate_expected_page_mm(expected_page_mm)
    norm_tolerance = _validate_tolerance_mm(tolerance_mm)
    norm_min_dpi = _validate_min_bitmap_dpi(min_bitmap_dpi)
    norm_probe = _validate_font_probe(font_probe)
    for name, value in (("min_line_width_mm", min_line_width_mm), ("max_total_ink_pct", max_total_ink_pct),
                        ("expected_bleed_mm", expected_bleed_mm)):
        if value is not None and (not _is_finite_number(value) or value < 0):
            raise ValueError(f"{name} must be finite and non-negative")
    pages, all_shapes, snapshot_complete, all_findings = _snapshot_shapes(document)
    page_report, page_findings = _check_page_dimensions(pages, norm_expected_page, norm_tolerance)
    all_findings.extend(page_findings)

    overflow_report, overflow_findings = _check_text_overflow(all_shapes)
    all_findings.extend(overflow_findings)

    font_report, font_findings = _check_fonts_and_glyphs(all_shapes, norm_probe, strict_font_substitution)
    all_findings.extend(font_findings)

    bitmap_report, bitmap_findings = _check_bitmaps(all_shapes, norm_min_dpi)
    bitmap_report["coverage"] = "inventory_only" if norm_min_dpi is None else "dpi_threshold"
    all_findings.extend(bitmap_findings)

    color_report, color_findings = _check_color_inventory(
        all_shapes, forbid_white_overprint=forbid_white_overprint, max_total_ink_pct=max_total_ink_pct)
    all_findings.extend(color_findings)

    checks = {"page_dimensions": page_report, "text_overflow": overflow_report,
              "fonts": font_report, "bitmaps": bitmap_report, "colors": color_report}
    if min_line_width_mm is not None:
        checks["line_width"], findings = _check_lines(all_shapes, min_line_width_mm)
        all_findings.extend(findings)
    if expected_bleed_mm is not None:
        checks["bleed"], findings = _check_bleed(pages, expected_bleed_mm, norm_tolerance)
        all_findings.extend(findings)
    return _report(pages, all_shapes, snapshot_complete, checks, all_findings)
