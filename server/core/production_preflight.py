"""Production preflight analyzer for CorelDRAW semantic document snapshots.

Pure Python structural, geometric, font/glyph, bitmap, and color analyzer.
Operates strictly on semantic_document snapshot data structures without Corel
imports, COM calls, doc.Unit writes, scratch text objects, or swallowed exceptions.

Scope & Limitations:
- Analyzes page dimensions, paragraph text overflow, font and glyph availability,
  effective bitmap DPI against thresholds, and concise native color inventory.
- Preserves distinctions between missing, unknown, zero, and false states.
- Missing applicable evidence or callback failure produces incomplete/unknown status,
  never a false-pass.
- Does NOT claim PDF/X certification, font licensing, natural-language quality,
  or visual correctness.
- Off-Windows execution or unprovided font_probe produces incomplete font verification.
"""
from __future__ import annotations

import collections
import math
import typing


CDR_BITMAP_SHAPE = 5
CDR_TEXT_SHAPE = 6


def _is_finite_number(value: typing.Any) -> bool:
    """Check if value is a real finite number (int or float, not bool)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return not (math.isnan(value) or math.isinf(value))


def _json_numbers(value):
    """Retain invalid native numbers as readable evidence in strict JSON."""
    if isinstance(value, float) and not math.isfinite(value):
        return repr(value)
    if isinstance(value, dict):
        return {key: _json_numbers(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_numbers(item) for item in value]
    return value


def _validate_expected_page_mm(
    expected_page_mm: tuple[float, float] | list[float] | dict[str, float] | None,
) -> tuple[float, float] | None:
    """Validate and normalize expected_page_mm parameter."""
    if expected_page_mm is None:
        return None

    w: typing.Any = None
    h: typing.Any = None

    if isinstance(expected_page_mm, (tuple, list)):
        if len(expected_page_mm) != 2:
            raise ValueError(
                f"expected_page_mm sequence must have exactly 2 elements (width, height), got {len(expected_page_mm)}"
            )
        w, h = expected_page_mm[0], expected_page_mm[1]
    elif isinstance(expected_page_mm, dict):
        if "width" not in expected_page_mm or "height" not in expected_page_mm:
            raise ValueError("expected_page_mm dict must contain 'width' and 'height' keys")
        w, h = expected_page_mm["width"], expected_page_mm["height"]
    else:
        raise TypeError(
            f"expected_page_mm must be a tuple, list, or dict, got {type(expected_page_mm).__name__}"
        )

    if not _is_finite_number(w) or w <= 0:
        raise ValueError(f"expected_page_mm width must be a positive finite number, got {w!r}")
    if not _is_finite_number(h) or h <= 0:
        raise ValueError(f"expected_page_mm height must be a positive finite number, got {h!r}")

    return float(w), float(h)


def _validate_tolerance_mm(tolerance_mm: float) -> float:
    """Validate tolerance_mm parameter."""
    if not _is_finite_number(tolerance_mm) or tolerance_mm < 0:
        raise ValueError(f"tolerance_mm must be a non-negative finite number, got {tolerance_mm!r}")
    return float(tolerance_mm)


def _validate_min_bitmap_dpi(min_bitmap_dpi: float | None) -> float | None:
    """Validate min_bitmap_dpi parameter."""
    if min_bitmap_dpi is None:
        return None
    if not _is_finite_number(min_bitmap_dpi) or min_bitmap_dpi <= 0:
        raise ValueError(f"min_bitmap_dpi must be a positive finite number, got {min_bitmap_dpi!r}")
    return float(min_bitmap_dpi)


def _validate_font_probe(
    font_probe: typing.Callable[[str, str], dict[str, typing.Any]] | None,
) -> typing.Callable[[str, str], dict[str, typing.Any]] | None:
    """Validate font_probe parameter."""
    if font_probe is not None and not callable(font_probe):
        raise TypeError(f"font_probe must be callable or None, got {type(font_probe).__name__}")
    return font_probe


def _collect_shapes(shape_list: list[typing.Any], current_page_idx: int) -> list[dict[str, typing.Any]]:
    """Recursively collect and flatten shapes while preserving parent_path and page identity."""
    collected: list[dict[str, typing.Any]] = []

    def _walk(item: typing.Any, inherited_parent_path: list[str]) -> None:
        if not isinstance(item, dict):
            raise ValueError("Every semantic shape must be an object")

        shape_dict = dict(item)
        if "page" not in shape_dict:
            shape_dict["page"] = current_page_idx

        raw_parent = shape_dict.get("parent_path")
        if raw_parent is not None and isinstance(raw_parent, (list, tuple)):
            parent_path = [str(p) for p in raw_parent]
        else:
            parent_path = list(inherited_parent_path)
        shape_dict["parent_path"] = parent_path

        collected.append(shape_dict)

        sid = str(shape_dict.get("shape_id") or "")
        next_parent = parent_path + ([sid] if sid else [])
        for child_key in ("shapes", "children", "subshapes"):
            children = item.get(child_key)
            if isinstance(children, list):
                for child in children:
                    _walk(child, next_parent)

    for shape in shape_list:
        _walk(shape, [])

    return collected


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

        actual_w = float(raw_w)
        actual_h = float(raw_h)

        page_record: dict[str, typing.Any] = {
            "page": page_num,
            "width": round(actual_w, 4),
            "height": round(actual_h, 4),
            "unit": canvas.get("unit", "mm"),
            "status": "pass",
        }

        if expected_page_mm is not None:
            exp_w, exp_h = expected_page_mm
            diff_w = abs(actual_w - exp_w)
            diff_h = abs(actual_h - exp_h)
            page_record["expected"] = {"width": exp_w, "height": exp_h}
            page_record["diff"] = {"width": round(diff_w, 4), "height": round(diff_h, 4)}

            direct_ok = (diff_w <= tolerance_mm) and (diff_h <= tolerance_mm)
            if not direct_ok:
                overall_status = "fail"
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

        page_reports.append(page_record)

    report = {
        "status": overall_status,
        "expected_page_mm": expected_page_mm,
        "tolerance_mm": tolerance_mm,
        "total_pages": len(pages),
        "pages": page_reports,
    }
    return report, findings


def _check_text_overflow(
    all_shapes: list[dict[str, typing.Any]],
) -> tuple[dict[str, typing.Any], list[dict[str, typing.Any]]]:
    """Check text overflow state on all text shapes, including linked and empty frames."""
    findings: list[dict[str, typing.Any]] = []
    text_shapes: list[dict[str, typing.Any]] = []

    for s in all_shapes:
        kind = s.get("native_type")
        stype = str(s.get("type") or "").lower()
        if kind == CDR_TEXT_SHAPE or stype == "text" or "text_overflow" in s:
            text_shapes.append(s)

    if not text_shapes:
        return {
            "status": "not_applicable",
            "total_text_shapes": 0,
            "overflow_count": 0,
            "unverified_count": 0,
            "overflow_items": [],
        }, findings

    overflow_items: list[dict[str, typing.Any]] = []
    unverified_items: list[dict[str, typing.Any]] = []

    for s in text_shapes:
        sid = str(s.get("shape_id") or "")
        page = s.get("page")
        name = str(s.get("name") or "")
        parent_path = s.get("parent_path", [])
        text_content = str(s.get("text") if s.get("text") is not None else s.get("story") or "")
        preview = text_content[:50] if text_content else ""

        if s.get("text_overflow") is not True and s.get("text_overflow") is not False:
            unverified_items.append({
                "shape_id": sid,
                "page": page,
                "name": name,
                "parent_path": parent_path,
            })
            findings.append({
                "level": "incomplete",
                "code": "text_overflow_unverified",
                "shape_id": sid,
                "page": page,
                "name": name,
                "parent_path": parent_path,
                "message": f"Text shape {sid} on page {page} has missing or unknown text_overflow evidence",
            })
        elif s["text_overflow"] is True:
            overflow_items.append({
                "shape_id": sid,
                "page": page,
                "name": name,
                "parent_path": parent_path,
                "content_preview": preview,
            })
            findings.append({
                "level": "error",
                "code": "text_overflow",
                "shape_id": sid,
                "page": page,
                "name": name,
                "parent_path": parent_path,
                "content_preview": preview,
                "message": f"Text shape {sid} on page {page} has reported paragraph text overflow",
            })
        else:
            # Explicit False
            pass

    if overflow_items:
        status = "fail"
    elif unverified_items:
        status = "incomplete"
    else:
        status = "pass"

    report = {
        "status": status,
        "total_text_shapes": len(text_shapes),
        "overflow_count": len(overflow_items),
        "unverified_count": len(unverified_items),
        "overflow_items": overflow_items,
    }
    return report, findings


def _check_fonts_and_glyphs(
    all_shapes: list[dict[str, typing.Any]],
    font_probe: typing.Callable[[str, str], dict[str, typing.Any]] | None,
) -> tuple[dict[str, typing.Any], list[dict[str, typing.Any]]]:
    """Inspect fonts, character runs, and probe glyph coverage."""
    findings: list[dict[str, typing.Any]] = []
    text_shapes: list[dict[str, typing.Any]] = []

    for s in all_shapes:
        kind = s.get("native_type")
        stype = str(s.get("type") or "").lower()
        if kind == CDR_TEXT_SHAPE or stype == "text" or "text_runs" in s or "text" in s:
            text_shapes.append(s)

    extracted_runs: list[dict[str, typing.Any]] = []
    total_characters = 0
    missing_font_evidence_count = 0

    for s in text_shapes:
        sid = str(s.get("shape_id") or "")
        page = s.get("page")
        parent_path = s.get("parent_path", [])

        runs = s.get("text_runs")
        if isinstance(runs, list) and runs:
            run_texts = []
            for r in runs:
                if not isinstance(r, dict):
                    missing_font_evidence_count += 1
                    continue
                font = r.get("font") or r.get("Font") or r.get("font_name")
                if not font and isinstance(s.get("text_style"), dict):
                    font = s["text_style"].get("Font") or s["text_style"].get("font")
                text = str(r.get("text") if r.get("text") is not None else r.get("Text") or r.get("content") or "")
                run_texts.append(text)
                extracted_runs.append({
                    "font": font,
                    "text": text,
                    "shape_id": sid,
                    "page": page,
                    "parent_path": parent_path,
                })
                total_characters += len(text)
                if not font and text:
                    missing_font_evidence_count += 1
            story = s.get("text")
            if isinstance(story, str) and "".join(run_texts) != story:
                missing_font_evidence_count += 1
                total_characters += max(0, len(story)-sum(map(len, run_texts)))
        else:
            font = None
            if isinstance(s.get("text_style"), dict):
                font = s["text_style"].get("Font") or s["text_style"].get("font")
            if not font:
                font = s.get("font") or s.get("font_name")
            text = str(s.get("text") if s.get("text") is not None else s.get("story") or "")
            extracted_runs.append({
                "font": font,
                "text": text,
                "shape_id": sid,
                "page": page,
                "parent_path": parent_path,
            })
            total_characters += len(text)
            if not font and text:
                missing_font_evidence_count += 1

    if not text_shapes or (total_characters == 0 and missing_font_evidence_count == 0):
        return {
            "status": "not_applicable",
            "total_text_shapes": len(text_shapes),
            "total_characters": total_characters,
            "fonts_used": [],
            "missing_glyphs_count": 0,
        }, findings

    fonts_used = sorted(list({r["font"] for r in extracted_runs if r["font"]}))

    if missing_font_evidence_count > 0:
        findings.append({
            "level": "incomplete",
            "code": "missing_font_evidence",
            "count": missing_font_evidence_count,
            "message": f"{missing_font_evidence_count} text run(s) have text characters but missing font specification",
        })

    if font_probe is None:
        findings.append({
            "level": "info",
            "code": "font_probe_not_provided",
            "message": "font_probe callback was not provided; font installation and glyph coverage not verified",
        })
        return {
            "status": "incomplete",
            "total_text_shapes": len(text_shapes),
            "total_characters": total_characters,
            "fonts_used": fonts_used,
            "probe_executed": False,
            "missing_glyphs_count": 0,
        }, findings

    probe_cache: dict[tuple[str, str], tuple[typing.Any, Exception | None]] = {}
    has_error = False
    has_incomplete = (missing_font_evidence_count > 0)
    missing_glyphs_count = 0

    for run in extracted_runs:
        font = run["font"]
        text = run["text"]
        sid = run["shape_id"]
        page = run["page"]
        parent_path = run["parent_path"]

        if not font or not text:
            continue

        cache_key = (font, text)
        if cache_key in probe_cache:
            probe_result, exc = probe_cache[cache_key]
        else:
            try:
                probe_result = font_probe(font, text)
                exc = None
            except Exception as e:
                probe_result = None
                exc = e
            probe_cache[cache_key] = (probe_result, exc)

        if exc is not None:
            has_incomplete = True
            findings.append({
                "level": "incomplete",
                "code": "font_probe_failed",
                "font": font,
                "shape_id": sid,
                "page": page,
                "parent_path": parent_path,
                "error_type": type(exc).__name__,
                "message": f"Font probe failed for font '{font}' on shape {sid} (page {page}): {exc}",
            })
            continue

        if not isinstance(probe_result, dict):
            has_incomplete = True
            findings.append({
                "level": "incomplete",
                "code": "font_probe_invalid_result",
                "font": font,
                "shape_id": sid,
                "page": page,
                "message": f"Font probe returned non-dict result for font '{font}' on shape {sid}",
            })
            continue

        if probe_result.get("status") == "not_verified_off_windows":
            has_incomplete = True
            findings.append({
                "level": "incomplete",
                "code": "font_not_verified_off_windows",
                "font": font,
                "shape_id": sid,
                "page": page,
                "message": f"Font '{font}' glyph coverage not verified off-Windows",
            })
            continue

        glyphs = probe_result.get("missing_glyphs")
        if (probe_result.get("status") not in (None, "pass", "ok", "verified")
                or not isinstance(probe_result.get("resolved_font"), str) or not probe_result["resolved_font"].strip()
                or not isinstance(glyphs, list) or any(not isinstance(c, str) or len(c) != 1 for c in glyphs)
                or ("checked_characters" in probe_result and
                    probe_result["checked_characters"] != len(text.replace("\r", "").replace("\n", "").replace("\t", "")))):
            has_incomplete = True
            findings.append({"level": "incomplete", "code": "font_probe_incomplete", "font": font,
                             "shape_id": sid, "page": page,
                             "message": "Font probe did not return complete supported glyph evidence"})
            continue

        requested_font = probe_result.get("requested_font") or font
        resolved_font = probe_result.get("resolved_font")
        if resolved_font and str(resolved_font).strip().casefold() != str(requested_font).strip().casefold():
            findings.append({
                "level": "warning",
                "code": "substitution_or_alias",
                "font": requested_font,
                "resolved_font": resolved_font,
                "shape_id": sid,
                "page": page,
                "parent_path": parent_path,
                "message": (
                    f"Font '{requested_font}' resolved to '{resolved_font}' on shape {sid} (page {page}); "
                    "treated as possible localized alias or system substitution"
                ),
            })

        missing_glyphs = probe_result.get("missing_glyphs") or []
        if missing_glyphs:
            has_error = True
            missing_glyphs_count += len(missing_glyphs)
            codepoints = [f"U+{ord(c):04X}" for c in missing_glyphs]
            findings.append({
                "level": "error",
                "code": "missing_glyphs",
                "font": requested_font,
                "resolved_font": resolved_font,
                "shape_id": sid,
                "page": page,
                "parent_path": parent_path,
                "missing_glyphs": list(missing_glyphs),
                "codepoints": codepoints,
                "message": (
                    f"Shape {sid} on page {page} has missing glyphs for font '{requested_font}': "
                    f"{', '.join(codepoints)}"
                ),
            })

    if has_error:
        status = "fail"
    elif has_incomplete:
        status = "incomplete"
    else:
        status = "pass"

    report = {
        "status": status,
        "total_text_shapes": len(text_shapes),
        "total_characters": total_characters,
        "fonts_used": fonts_used,
        "probe_executed": True,
        "missing_glyphs_count": missing_glyphs_count,
    }
    return report, findings


def _check_bitmaps(
    all_shapes: list[dict[str, typing.Any]],
    min_bitmap_dpi: float | None,
) -> tuple[dict[str, typing.Any], list[dict[str, typing.Any]]]:
    """Inspect bitmap shapes and verify effective DPI against min_bitmap_dpi."""
    findings: list[dict[str, typing.Any]] = []
    bitmap_shapes: list[dict[str, typing.Any]] = []

    for s in all_shapes:
        kind = s.get("native_type")
        stype = str(s.get("type") or "").lower()
        if kind == CDR_BITMAP_SHAPE or stype == "bitmap" or "bitmap" in s:
            bitmap_shapes.append(s)

    if not bitmap_shapes:
        return {
            "status": "not_applicable",
            "total_bitmaps": 0,
            "min_bitmap_dpi": min_bitmap_dpi,
            "low_dpi_count": 0,
            "missing_dpi_count": 0,
            "bitmaps": [],
        }, findings

    has_error = False
    has_incomplete = False
    low_dpi_count = 0
    missing_dpi_count = 0
    bitmap_reports: list[dict[str, typing.Any]] = []

    for s in bitmap_shapes:
        sid = str(s.get("shape_id") or "")
        page = s.get("page")
        name = str(s.get("name") or "")
        parent_path = s.get("parent_path", [])

        bm = s.get("bitmap")
        if isinstance(bm, dict):
            mode = bm.get("mode") or "unknown"
            w_px = bm.get("pixel_width")
            h_px = bm.get("pixel_height")
            dpi_x = bm.get("dpi_x")
            dpi_y = bm.get("dpi_y")
        else:
            mode = s.get("mode") or "unknown"
            w_px = s.get("pixel_width")
            h_px = s.get("pixel_height")
            dpi_x = s.get("dpi_x")
            dpi_y = s.get("dpi_y")

        record: dict[str, typing.Any] = {
            "shape_id": sid,
            "page": page,
            "name": name,
            "parent_path": parent_path,
            "mode": mode,
            "pixel_width": w_px,
            "pixel_height": h_px,
            "dpi_x": dpi_x,
            "dpi_y": dpi_y,
            "status": "pass",
        }

        if isinstance(bm,dict) and 'effective_resolution' in bm:
            precise=bm['effective_resolution']
            if isinstance(precise,dict):
                record.update(native_dpi_x=dpi_x,native_dpi_y=dpi_y,
                              measurement=precise.get('measurement'))
                dpi_x,dpi_y=precise.get('dpi_x'),precise.get('dpi_y')
            else:
                dpi_x=dpi_y=None
            record.update(dpi_x=dpi_x,dpi_y=dpi_y)

        if min_bitmap_dpi is not None:
            if dpi_x is None or dpi_y is None:
                has_incomplete = True
                missing_dpi_count += 1
                record["status"] = "incomplete"
                findings.append({
                    "level": "incomplete",
                    "code": "bitmap_dpi_missing",
                    "shape_id": sid,
                    "page": page,
                    "name": name,
                    "parent_path": parent_path,
                    "dpi_x": dpi_x,
                    "dpi_y": dpi_y,
                    "min_bitmap_dpi": min_bitmap_dpi,
                    "message": f"Bitmap {sid} on page {page} has missing DPI metadata (dpi_x={dpi_x!r}, dpi_y={dpi_y!r})",
                })
            elif not _is_finite_number(dpi_x) or not _is_finite_number(dpi_y) or dpi_x <= 0 or dpi_y <= 0:
                has_error = True
                low_dpi_count += 1
                record["status"] = "fail"
                findings.append({
                    "level": "error",
                    "code": "bitmap_dpi_invalid",
                    "shape_id": sid,
                    "page": page,
                    "name": name,
                    "parent_path": parent_path,
                    "dpi_x": dpi_x,
                    "dpi_y": dpi_y,
                    "min_bitmap_dpi": min_bitmap_dpi,
                    "message": f"Bitmap {sid} on page {page} has invalid/zero DPI: dpi_x={dpi_x!r}, dpi_y={dpi_y!r}",
                })
            else:
                eff_x = float(dpi_x)
                eff_y = float(dpi_y)
                if eff_x < min_bitmap_dpi or eff_y < min_bitmap_dpi:
                    has_error = True
                    low_dpi_count += 1
                    record["status"] = "fail"
                    findings.append({
                        "level": "error",
                        "code": "bitmap_dpi_low",
                        "shape_id": sid,
                        "page": page,
                        "name": name,
                        "parent_path": parent_path,
                        "dpi_x": eff_x,
                        "dpi_y": eff_y,
                        "min_bitmap_dpi": min_bitmap_dpi,
                        "message": (
                            f"Bitmap {sid} on page {page} effective DPI ({eff_x:.1f} x {eff_y:.1f}) "
                            f"is below required minimum {min_bitmap_dpi:.1f}"
                        ),
                    })
        else:
            if dpi_x is not None and (_is_finite_number(dpi_x) and dpi_x <= 0):
                findings.append({
                    "level": "warning",
                    "code": "bitmap_dpi_zero",
                    "shape_id": sid,
                    "page": page,
                    "message": f"Bitmap {sid} on page {page} has non-positive DPI: dpi_x={dpi_x}",
                })

        bitmap_reports.append(record)

    if has_error:
        status = "fail"
    elif has_incomplete:
        status = "incomplete"
    else:
        status = "pass"

    report = {
        "status": status,
        "total_bitmaps": len(bitmap_shapes),
        "min_bitmap_dpi": min_bitmap_dpi,
        "low_dpi_count": low_dpi_count,
        "missing_dpi_count": missing_dpi_count,
        "bitmaps": bitmap_reports,
    }
    return report, findings


def _inspect_color_entry(color_dict: typing.Any) -> tuple[str, str] | None:
    """Parse color dict and return (model, representation_str) or None."""
    if not isinstance(color_dict, dict):
        return None

    name = str(color_dict.get("Name") or color_dict.get("name") or "").strip()
    ctype = color_dict.get("Type")
    if color_dict.get("is_spot") is True or ctype in ("spot", "pantone"):
        return ("spot", name)

    c = color_dict.get("CMYKCyan", color_dict.get("c"))
    m = color_dict.get("CMYKMagenta", color_dict.get("m"))
    y = color_dict.get("CMYKYellow", color_dict.get("y"))
    k = color_dict.get("CMYKBlack", color_dict.get("k"))
    if ctype in (2, "cmyk") and all(_is_finite_number(val) for val in (c, m, y, k)):
        c_val = round(float(c or 0), 2)
        m_val = round(float(m or 0), 2)
        y_val = round(float(y or 0), 2)
        k_val = round(float(k or 0), 2)
        return ("cmyk", f"C{c_val:.0f} M{m_val:.0f} Y{y_val:.0f} K{k_val:.0f}")

    r = color_dict.get("RGBRed", color_dict.get("r"))
    g = color_dict.get("RGBGreen", color_dict.get("g"))
    b = color_dict.get("RGBBlue", color_dict.get("b"))
    if ctype in (5, "rgb") and all(_is_finite_number(val) for val in (r, g, b)):
        r_val = int(round(float(r or 0)))
        g_val = int(round(float(g or 0)))
        b_val = int(round(float(b or 0)))
        return ("rgb", f"R{r_val} G{g_val} B{b_val}")

    gray = color_dict.get("Gray", color_dict.get("gray"))
    if gray is not None or ctype in ("gray", "grayscale"):
        return ("grayscale", f"Gray{float(gray or 0):.0f}")

    if name:
        return ("named", name)

    return None


def _check_color_inventory(
    all_shapes: list[dict[str, typing.Any]],
    pages: list[dict[str, typing.Any]],
) -> tuple[dict[str, typing.Any], list[dict[str, typing.Any]]]:
    """Compile concise native color inventory across vector shapes and bitmaps."""
    findings: list[dict[str, typing.Any]] = []
    cmyk_colors: set[str] = set()
    rgb_colors: set[str] = set()
    spot_colors: set[str] = set()
    grayscale_colors: set[str] = set()
    other_colors: set[str] = set()
    bitmap_modes: dict[str, int] = collections.defaultdict(int)

    for s in all_shapes:
        spot = s.get("fill_details", {}).get("spot")
        if isinstance(spot, dict) and spot.get("is_spot") is True:
            spot_colors.add(str(spot.get("spot_name") or spot.get("spot_id")))
        fill = s.get("fill")
        if isinstance(fill, dict):
            parsed = _inspect_color_entry(fill.get("color"))
            if parsed:
                model, repr_str = parsed
                if model == "cmyk": cmyk_colors.add(repr_str)
                elif model == "rgb": rgb_colors.add(repr_str)
                elif model == "spot": spot_colors.add(repr_str)
                elif model == "grayscale": grayscale_colors.add(repr_str)
                else: other_colors.add(repr_str)

        outline = s.get("outline")
        if isinstance(outline, dict):
            parsed = _inspect_color_entry(outline.get("color"))
            if parsed:
                model, repr_str = parsed
                if model == "cmyk": cmyk_colors.add(repr_str)
                elif model == "rgb": rgb_colors.add(repr_str)
                elif model == "spot": spot_colors.add(repr_str)
                elif model == "grayscale": grayscale_colors.add(repr_str)
                else: other_colors.add(repr_str)

        if "color" in s:
            parsed = _inspect_color_entry(s.get("color"))
            if parsed:
                model, repr_str = parsed
                if model == "cmyk": cmyk_colors.add(repr_str)
                elif model == "rgb": rgb_colors.add(repr_str)
                elif model == "spot": spot_colors.add(repr_str)
                elif model == "grayscale": grayscale_colors.add(repr_str)
                else: other_colors.add(repr_str)

        kind = s.get("native_type")
        stype = str(s.get("type") or "").lower()
        if kind == CDR_BITMAP_SHAPE or stype == "bitmap" or "bitmap" in s:
            bm = s.get("bitmap")
            mode = (bm.get("mode") if isinstance(bm, dict) else s.get("mode")) or "unknown"
            bitmap_modes[str(mode).lower()] += 1

    report = {
        "status": "pass",
        "cmyk_colors": sorted(list(cmyk_colors)),
        "rgb_colors": sorted(list(rgb_colors)),
        "spot_colors": sorted(list(spot_colors)),
        "grayscale_colors": sorted(list(grayscale_colors)),
        "other_colors": sorted(list(other_colors)),
        "bitmap_modes": dict(bitmap_modes),
        "counts": {
            "cmyk": len(cmyk_colors),
            "rgb": len(rgb_colors),
            "spot": len(spot_colors),
            "grayscale": len(grayscale_colors),
            "bitmaps_by_mode": dict(bitmap_modes),
        },
        "has_rgb": bool(rgb_colors or bitmap_modes.get("rgb", 0)),
        "has_cmyk": bool(cmyk_colors or bitmap_modes.get("cmyk", 0)),
        "has_spot": bool(spot_colors),
    }
    return report, findings


def assess_document(
    document: dict[str, typing.Any],
    *,
    expected_page_mm: tuple[float, float] | list[float] | dict[str, float] | None = None,
    min_bitmap_dpi: float | None = None,
    font_probe: typing.Callable[[str, str], dict[str, typing.Any]] | None = None,
    tolerance_mm: float = 0.01,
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

    all_findings: list[dict[str, typing.Any]] = []

    page_report, page_findings = _check_page_dimensions(pages, norm_expected_page, norm_tolerance)
    all_findings.extend(page_findings)

    overflow_report, overflow_findings = _check_text_overflow(all_shapes)
    all_findings.extend(overflow_findings)

    font_report, font_findings = _check_fonts_and_glyphs(all_shapes, norm_probe)
    all_findings.extend(font_findings)

    bitmap_report, bitmap_findings = _check_bitmaps(all_shapes, norm_min_dpi)
    all_findings.extend(bitmap_findings)

    color_report, color_findings = _check_color_inventory(all_shapes, pages)
    all_findings.extend(color_findings)

    checks_status = {
        "page_dimensions": page_report["status"],
        "text_overflow": overflow_report["status"],
        "fonts": font_report["status"],
        "bitmaps": bitmap_report["status"],
        "colors": color_report["status"],
    }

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
        "summary": {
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
        "checks": {
            "page_dimensions": page_report,
            "text_overflow": overflow_report,
            "fonts": font_report,
            "bitmaps": bitmap_report,
            "colors": color_report,
        },
        "findings": all_findings,
    })
