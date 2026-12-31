"""Numeric and shape normalization."""
from __future__ import annotations
import math
import typing


CDR_BITMAP_SHAPE = 5
CDR_TEXT_SHAPE = 6

_MM_PER_UNIT = {
    "mm": 1.0, "cm": 10.0, "m": 1000.0,
    "in": 25.4, "inch": 25.4, "inches": 25.4,
    "pt": 25.4 / 72, "point": 25.4 / 72, "points": 25.4 / 72,
    "pica": 25.4 / 6, "picas": 25.4 / 6,
    0: 0.0001, 1: 25.4, 3: 1.0, 4: 10.0, 14: 25.4 / 72,
}


def _unit_factor(unit):
    if unit is None:
        return 1.0
    if isinstance(unit, str):
        unit = unit.strip().casefold()
    elif not _is_finite_number(unit):
        return None
    return _MM_PER_UNIT.get(unit)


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
