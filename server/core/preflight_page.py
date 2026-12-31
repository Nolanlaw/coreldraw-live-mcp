"""Page dimensions and tolerances."""
from __future__ import annotations
import typing
from core.preflight_inputs import _unit_factor, _is_finite_number


def _compare_dimensions(page_record, actual_w, actual_h, expected_page_mm, tolerance_mm, findings):
    page_num = page_record["page"]
    exp_w, exp_h = expected_page_mm
    diff_w = abs(actual_w - exp_w)
    diff_h = abs(actual_h - exp_h)
    page_record["expected"] = {"width": exp_w, "height": exp_h}
    page_record["diff"] = {"width": round(diff_w, 4), "height": round(diff_h, 4)}

    direct_ok = (diff_w <= tolerance_mm) and (diff_h <= tolerance_mm)
    if not direct_ok:
        page_record["status"] = "fail"
        rot_diff_w = abs(actual_w - exp_h)
        rot_diff_h = abs(actual_h - exp_w)
        is_rotated = (rot_diff_w <= tolerance_mm) and (rot_diff_h <= tolerance_mm) and (exp_w != exp_h)

        msg = (
            f"Page {page_num} dimensions ({actual_w:.2f} x {actual_h:.2f} mm) "
            f"differ from expected ({exp_w:.2f} x {exp_h:.2f} mm) "
            f"by ({diff_w:.2f}, {diff_h:.2f} mm), exceeding tolerance {tolerance_mm:.2f} mm"
        )
        if is_rotated:
            msg += " (dimensions match rotated orientation)"

        findings.append({
            "level": "error",
            "code": "page_dimension_mismatch",
            "page": page_num,
            "actual_width": round(actual_w, 4),
            "actual_height": round(actual_h, 4),
            "expected_width": exp_w,
            "expected_height": exp_h,
            "diff_width": round(diff_w, 4),
            "diff_height": round(diff_h, 4),
            "tolerance_mm": tolerance_mm,
            "orientation_mismatch": is_rotated,
            "message": msg,
        })


def _check_page_dimensions(
    pages: list[dict[str, typing.Any]],
    expected_page_mm: tuple[float, float] | None,
    tolerance_mm: float,
) -> tuple[dict[str, typing.Any], list[dict[str, typing.Any]]]:
    """Check canvas dimensions for all pages."""
    findings: list[dict[str, typing.Any]] = []
    page_reports: list[dict[str, typing.Any]] = []
    overall_status = "pass"

    for idx, page in enumerate(pages):
        page_num = page.get("page") or page.get("index") or (idx + 1)
        canvas = page.get("canvas")

        if not isinstance(canvas, dict):
            overall_status = "fail"
            findings.append({
                "level": "error",
                "code": "page_canvas_missing",
                "page": page_num,
                "message": f"Page {page_num} canvas metadata is missing or invalid",
            })
            page_reports.append({
                "page": page_num,
                "status": "fail",
                "error": "canvas_missing",
            })
            continue

        raw_w = canvas.get("width")
        raw_h = canvas.get("height")

        w_valid = _is_finite_number(raw_w) and raw_w > 0
        h_valid = _is_finite_number(raw_h) and raw_h > 0

        if not w_valid or not h_valid:
            overall_status = "fail"
            findings.append({
                "level": "error",
                "code": "page_dimension_invalid",
                "page": page_num,
                "actual_width": raw_w,
                "actual_height": raw_h,
                "message": f"Page {page_num} canvas dimensions are invalid (width={raw_w!r}, height={raw_h!r})",
            })
            page_reports.append({
                "page": page_num,
                "status": "fail",
                "width": raw_w,
                "height": raw_h,
                "error": "dimension_invalid",
            })
            continue

        unit = canvas.get("unit")
        factor = _unit_factor(unit)
        if factor is None:
            overall_status = "fail"
            findings.append({"level": "error", "code": "page_unit_unsupported", "page": page_num,
                             "message": f"Page {page_num} has unsupported canvas unit {unit!r}"})
            page_reports.append({"page": page_num, "status": "fail", "unit": unit,
                                 "error": "unsupported_unit"})
            continue
        actual_w = raw_w * factor
        actual_h = raw_h * factor

        page_record: dict[str, typing.Any] = {
            "page": page_num,
            "width": round(actual_w, 4),
            "height": round(actual_h, 4),
            "unit": "mm",
            "source_unit": "mm" if unit is None else unit,
            "status": "pass",
        }

        if expected_page_mm is not None:
            _compare_dimensions(page_record, actual_w, actual_h, expected_page_mm, tolerance_mm, findings)
            if page_record["status"] == "fail":
                overall_status = "fail"
        page_reports.append(page_record)

    report = {
        "status": overall_status,
        "expected_page_mm": expected_page_mm,
        "tolerance_mm": tolerance_mm,
        "total_pages": len(pages),
        "pages": page_reports,
    }
    return report, findings
