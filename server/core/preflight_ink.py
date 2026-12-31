"""Colors, coverage, bleed and lines."""
from __future__ import annotations
import collections
import math
from core.preflight_inputs import _unit_factor, _is_finite_number, CDR_BITMAP_SHAPE


def _serialized_color(node, enabled):
    # Native character styles serialize paint as RGB255,USER,r,g,b,... or CMYK,USER,c,m,y,k,...
    parts = node.split(",")
    model = {"rgb255": "rgb", "rgb": "rgb", "cmyk": "cmyk"}.get(parts[0].casefold())
    if model:
        start = 2 if len(parts) > 1 and parts[1].upper() == "USER" else 1
        try:
            channels = tuple(float(v) for v in parts[start:start + len(model)])
        except ValueError:
            return
        if len(channels) == len(model) and all(map(math.isfinite, channels)):
            yield model, channels, enabled


def _channel_list(node, field, enabled):
    model = field.split("_")[-1]
    if field == "cmyk_u8" and len(node) == 4 and all(map(_is_finite_number, node)):
        return "cmyk", tuple(v * 100 / 255 for v in node), enabled
    elif model in ("rgb", "cmyk") and len(node) == len(model) and all(map(_is_finite_number, node)):
        return model, tuple(node), enabled


def _is_spot(data, kind, name):
    return (kind in ("25", "spot", "pantone") or data.get("is_spot") is True or data.get("isspot") is True
            or data.get("spot") is True or data.get("spot_name") or data.get("spotcolorname")
            or (name and (data.get("spot_id") or data.get("spotcolorid")
                          or ("tint" in data and data.get("paletteidentifier")))))


def _process_colors(data, field, enabled, kind, name):
    for model, types, keys in (
        ("cmyk", ("2", "cmyk"), ("cmykcyan", "cmykmagenta", "cmykyellow", "cmykblack")),
        ("rgb", ("1", "5", "rgb"), ("rgbred", "rgbgreen", "rgbblue")),
    ):
        channels = tuple(data.get(key, data.get(short)) for key, short in zip(keys, model))
        if kind in types:
            values = data.get("channels", data.get("values", data.get("components")))
            if isinstance(values, (list, tuple)) and len(values) == len(model):
                channels = tuple(values)
        if (not kind or kind in types) and all(map(_is_finite_number, channels)):
            yield model, channels, enabled
            break
    else:
        if _is_finite_number(data.get("gray")):
            yield "grayscale", f"Gray{data['gray']:.0f}", enabled
        elif name and field.endswith("color") and not ("rgb" in data or "cmyk" in data):
            yield "other", str(name), enabled


def _paint_colors(node, field, overprint=False, fill_overprint=False, outline_overprint=False, role="fill"):
    """Yield model, original channels or name, and the applicable overprint flag."""
    if "outline" in field:
        role = "outline"
    elif "fill" in field:
        role = "fill"
    if isinstance(node, dict):
        data = {key.casefold(): value for key, value in node.items() if isinstance(key, str)}
        fill_overprint |= data.get("overprintfill", data.get("overprint_fill")) is True
        outline_overprint |= data.get("overprintoutline", data.get("overprint_outline")) is True
        overprint |= data.get("overprint") in (True, "1", "-1")
    enabled = overprint or (outline_overprint if role == "outline" else fill_overprint)
    if isinstance(node, str) and field.endswith("color"):
        yield from _serialized_color(node, enabled)
        return
    if isinstance(node, (list, tuple)):
        color = _channel_list(node, field, enabled)
        if color is not None:
            yield color
        else:
            for item in node:
                yield from _paint_colors(item, field, overprint, fill_overprint, outline_overprint, role)
        return
    if not isinstance(node, dict):
        return

    kind = str(data.get("color_type", data.get("type", data.get("model", "")))).casefold()
    name = data.get("spot_name") or data.get("spotcolorname") or data.get("name")
    if _is_spot(data, kind, name):
        yield "spot", str(name or data.get("spot_id") or "unnamed spot"), enabled
        return  # Native spot colors may also expose process approximations.
    yield from _process_colors(data, field, enabled, kind, name)
    for key, value in data.items():
        if isinstance(value, (dict, list, tuple)) or key.endswith("color"):
            yield from _paint_colors(value, key, overprint, fill_overprint, outline_overprint, role)


def _check_color_inventory(all_shapes, *, forbid_white_overprint=False, max_total_ink_pct=None):
    """Inventory native paint trees and evaluate unrounded production channels."""
    findings = []
    cmyk_colors, rgb_colors, spot_colors, grayscale_colors, other_colors = set(), set(), set(), set(), set()
    inventory = {"cmyk": cmyk_colors, "rgb": rgb_colors, "spot": spot_colors,
                 "grayscale": grayscale_colors, "other": other_colors}
    bitmap_modes: dict[str, int] = collections.defaultdict(int)

    for s in all_shapes:
        for field in ("fill", "fill_details", "mesh", "outline", "text_runs", "text_style", "effects", "color"):
            if field not in s:
                continue
            for model, value, overprint in _paint_colors(
                    s.get(field), field, s.get("overprint") is True,
                    s.get("OverprintFill", s.get("overprint_fill")) is True,
                    s.get("OverprintOutline", s.get("overprint_outline")) is True):
                label = value
                if model in ("rgb", "cmyk"):
                    label = " ".join(f"{key}{channel:.0f}" for key, channel in zip(model.upper(), value))
                inventory[model].add(label)
                if not forbid_white_overprint and max_total_ink_pct is None:
                    continue
                where = {"level": "error", "shape_id": s.get("shape_id"), "page": s["page"],
                         "field": field, "color": label}
                if forbid_white_overprint and overprint and value in ((0, 0, 0, 0), (255, 255, 255)):
                    findings.append({**where, "code": "white_overprint",
                                     "message": "Pure white paint has overprint enabled"})
                if model == "cmyk" and max_total_ink_pct is not None and sum(value) > max_total_ink_pct:
                    findings.append({**where, "code": "total_ink_exceeded", "total_ink_pct": sum(value),
                                     "message": f"Total ink {sum(value)}% exceeds {max_total_ink_pct}%"})

        kind = s.get("native_type")
        stype = str(s.get("type") or "").lower()
        if kind == CDR_BITMAP_SHAPE or stype == "bitmap" or "bitmap" in s:
            bm = s.get("bitmap")
            mode = (bm.get("mode") if isinstance(bm, dict) else s.get("mode")) or "unknown"
            bitmap_modes[str(mode).lower()] += 1

    report = {
        "status": "fail" if findings else "pass",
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


def _box_mm(page, name):
    """Read width/height or [left, bottom, right, top] in mm unless explicitly tagged."""
    canvas = page.get("canvas")
    for source in (page, canvas if isinstance(canvas, dict) else {}):
        for key in (name + "_box_mm", name + "_box", name.title() + "Box", name + "Box", name + "box"):
            if key not in source:
                continue
            box = source[key]
            factor = 1.0
            if isinstance(box, dict):
                factor = _unit_factor(box.get("unit"))
                if "left" in box:
                    box = [box.get(k) for k in ("left", "bottom", "right", "top")]
                else:
                    box = [box.get(k + "_mm", box.get(k)) for k in ("width", "height")]
            if (factor and isinstance(box, (list, tuple)) and len(box) in (2, 4)
                    and all(map(_is_finite_number, box))):
                return tuple(v * factor for v in box)
            return None


def _check_bleed(pages, expected, tolerance):
    findings = []
    for index, page in enumerate(pages, 1):
        trim, bleed = _box_mm(page, "trim"), _box_mm(page, "bleed")
        number = page.get("page") or page.get("index") or index
        if not trim or not bleed:
            findings.append({"level": "incomplete", "code": "bleed_unverified", "page": number,
                             "message": "Missing or unreadable TrimBox or BleedBox"})
            continue
        if len(trim) == len(bleed) == 4:
            margins = [trim[0]-bleed[0], trim[1]-bleed[1], bleed[2]-trim[2], bleed[3]-trim[3]]
        else:
            def dimensions(box):
                return box if len(box) == 2 else (box[2]-box[0], box[3]-box[1])
            margins = [(b-t)/2 for b, t in zip(dimensions(bleed), dimensions(trim))]
        if any(abs(v - expected) > tolerance for v in margins):
            findings.append({"level": "error", "code": "bleed_mismatch", "page": number,
                             "margins_mm": margins, "message": f"Expected {expected} mm bleed per edge"})
    status = "fail" if any(f["level"] == "error" for f in findings) else "incomplete" if findings else "pass"
    return {"status": status, "expected_bleed_mm": expected}, findings


def _check_lines(shapes, minimum):
    findings = []
    for shape in shapes:
        outline = shape.get("outline") or {}
        if (not isinstance(outline, dict) or shape.get("visible") is False
                or outline.get("visible") is False or outline.get("type") in (0, "none")):
            continue
        width = outline.get("width_mm", shape.get("outline_width_mm"))
        if _is_finite_number(width) and 0 < width < minimum:
            findings.append({"level": "error", "code": "line_width_too_thin", "page": shape["page"],
                             "shape_id": shape.get("shape_id"), "width_mm": width,
                             "message": f"Outline width {width} mm is below {minimum} mm"})
    return {"status": "fail" if findings else "pass", "min_line_width_mm": minimum}, findings
