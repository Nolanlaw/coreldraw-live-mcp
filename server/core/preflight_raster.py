"""Resolution, transforms and bitmap evidence."""
from __future__ import annotations
import typing
from core.preflight_inputs import _is_finite_number, CDR_BITMAP_SHAPE


def _bitmap_record(s):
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
            if "effective_min_dpi" in precise:
                record["effective_min_dpi"] = precise["effective_min_dpi"]
            dpi_x,dpi_y=precise.get('dpi_x'),precise.get('dpi_y')
        else:
            dpi_x=dpi_y=None
        record.update(dpi_x=dpi_x,dpi_y=dpi_y)
    return record


def _check_resolution(record, min_bitmap_dpi, findings):
    sid, page, name = record["shape_id"], record["page"], record["name"]
    parent_path = record["parent_path"]
    dpi_x, dpi_y = record["dpi_x"], record["dpi_y"]
    if min_bitmap_dpi is not None:
        if dpi_x is None or dpi_y is None:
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
            minimum = record.get("effective_min_dpi", min(eff_x, eff_y))
            if not _is_finite_number(minimum) or min(eff_x, eff_y, minimum) < min_bitmap_dpi:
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
                    "effective_min_dpi": minimum,
                    "min_bitmap_dpi": min_bitmap_dpi,
                    "message": (
                        f"Bitmap {sid} on page {page} effective DPI {minimum!r} "
                        f"does not meet required minimum {min_bitmap_dpi:.1f}"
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
    bitmap_reports = [_bitmap_record(s) for s in bitmap_shapes]
    for record in bitmap_reports:
        _check_resolution(record, min_bitmap_dpi, findings)
    low_dpi_count = sum(r["status"] == "fail" for r in bitmap_reports)
    missing_dpi_count = sum(r["status"] == "incomplete" for r in bitmap_reports)
    if low_dpi_count:
        status = "fail"
    elif missing_dpi_count:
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
