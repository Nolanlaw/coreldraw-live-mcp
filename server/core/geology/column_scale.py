"""Lithology, unit conversion, ruler and bed placement."""
from __future__ import annotations

import math
import numpy as np
from .layout_avoidance import resolve_1d_vertical_labels
from .models import StratigraphicUnit
from dataclasses import dataclass


# Illustrative default palette. Project legends and supplied colors take precedence.
DEFAULT_LITHOLOGY_COLORS: dict[str, tuple[int, int, int]] = {
    "sandstone": (250, 240, 150),
    "sand": (252, 245, 170),
    "siltstone": (210, 225, 175),
    "silt": (215, 230, 185),
    "mudstone": (185, 185, 185),
    "shale": (160, 160, 160),
    "clay": (200, 195, 180),
    "claystone": (195, 190, 175),
    "limestone": (165, 210, 245),
    "dolomite": (195, 175, 225),
    "dolostone": (195, 175, 225),
    "conglomerate": (235, 195, 140),
    "breccia": (220, 180, 130),
    "coal": (60, 60, 60),
    "basalt": (235, 160, 160),
    "andesite": (240, 175, 175),
    "rhyolite": (245, 190, 190),
    "granite": (230, 140, 140),
    "volcanic": (240, 170, 170),
    "tuff": (225, 185, 185),
    "schist": (210, 195, 220),
    "gneiss": (220, 205, 230),
    "quartzite": (245, 235, 200),
    "evaporite": (210, 240, 240),
    "gypsum": (215, 245, 245),
    "halite": (225, 245, 245),
    "chert": (175, 215, 215),
}

# Common Chinese labels map to the same illustrative swatches; project colors
# supplied with the data still take precedence over these defaults.
CHINESE_LITHOLOGY_ALIASES = {
    '砂岩':'sandstone', '粉砂岩':'siltstone', '泥岩':'mudstone', '页岩':'shale',
    '黏土岩':'claystone', '粘土岩':'claystone', '石灰岩':'limestone', '灰岩':'limestone',
    '白云岩':'dolomite', '砾岩':'conglomerate', '角砾岩':'breccia', '煤':'coal',
    '玄武岩':'basalt', '安山岩':'andesite', '流纹岩':'rhyolite', '花岗岩':'granite',
    '凝灰岩':'tuff', '片岩':'schist', '片麻岩':'gneiss', '石英岩':'quartzite',
    '石膏':'gypsum', '盐岩':'halite',
}

_LITHOLOGY_MATCHES = tuple(sorted(
    {**{key: key for key in DEFAULT_LITHOLOGY_COLORS}, **CHINESE_LITHOLOGY_ALIASES}.items(),
    key=lambda pair: len(pair[0]), reverse=True,
))

# Grain-size profile width multipliers (Wentworth 1922 scale proxy)
GRAIN_SIZE_WIDTH_FACTORS: dict[str, float] = {
    "clay": 0.30,
    "silt": 0.45,
    "sand_very_fine": 0.55,
    "sand_fine": 0.65,
    "sand_medium": 0.75,
    "sand_coarse": 0.85,
    "sand_very_coarse": 0.92,
    "granule": 0.95,
    "conglomerate": 1.00,
    "breccia": 1.00,
}


def get_lithology_color(lithology: str, override: tuple[int, int, int] | None = None) -> tuple[int, int, int]:
    """Determine fill RGB for a given lithology name."""
    if override is not None:
        return tuple(override)
    lith_key = lithology.strip().lower()
    # Prefer the specific rock name over an embedded shorter name, e.g. a
    # claystone must not inherit the generic clay swatch.
    for key, name in _LITHOLOGY_MATCHES:
        if key in lith_key:
            return DEFAULT_LITHOLOGY_COLORS[name]
    # Default neutral sedimentary tint
    return (220, 220, 210)


def get_profile_width_factor(unit: StratigraphicUnit) -> float:
    """Calculate the normalized width factor (0.2 .. 1.0) for the weathering/grain-size profile."""
    if unit.weathering_resistance is not None:
        return max(0.2, min(1.0, float(unit.weathering_resistance)))
    if unit.grain_size_class:
        key = unit.grain_size_class.strip().lower()
        for g_key, factor in GRAIN_SIZE_WIDTH_FACTORS.items():
            if g_key in key:
                return factor
    # With no observed profile factor or grain-size class, use full width.
    return 1.0


def _ruler_steps(top, bottom, step):
    if top + step <= top:
        raise ValueError("The tick interval cannot advance the ruler at this depth")
    quotient = (bottom - top) / step
    if not math.isfinite(quotient) or quotient > 10000:
        raise ValueError("The requested depth ruler exceeds 10000 steps. Increase the tick interval")
    # Include an endpoint rounded one ulp below an exact multiple, e.g. 0.3 / 0.1.
    return math.floor(math.nextafter(quotient, math.inf))


def _column_widths(cfg, has_thin_beds):
    # Keep the requested log width and the 20 mm ruler (14.1488 mm measured
    # header plus padding). Share remaining space between the text lanes.
    ruler = 20.0 if cfg.show_ruler else 0.0
    available = cfg.page_width_mm - 2 * cfg.margin_mm - ruler - cfg.column_width_mm
    # Reserve 27 mm for "Lithology / Th (m)" (about 24.1 mm plus padding).
    minimum = 18.0 + 27.0 + 18.0
    notes = min(54.0, available - minimum) if has_thin_beds else 0.0
    if available < minimum or (has_thin_beds and notes < 30.0):
        raise ValueError("Page too narrow for the log and labels. Reduce column_width_mm or widen the page")
    text_width = min(96.0, available - notes)
    formation = max(18.0, text_width * 26 / 96)
    lithology = max(27.0, text_width * 28 / 96)
    return ruler, formation, cfg.column_width_mm, lithology, text_width - formation - lithology, notes


def _thin_bed_labels(thin_beds, width):
    def estimated_width(text):
        return sum(1.4 if c.isascii() else 2.4 for c in text)

    labels = {}
    for number, unit in enumerate(thin_beds, 1):
        identity = f"[{number}] {unit.unit_id} · {unit.formation}"
        rock = f"{unit.lithology} ({unit.thickness:.8g} {unit.depth_unit})"
        text = f"{identity} · {rock}"
        # Break at a field boundary before the frame wraps inside a rock name.
        if estimated_width(text) > width:
            text = f"{identity}\r{rock}"
        rows = sum(math.ceil(estimated_width(line) / width) for line in text.split("\r"))
        height = 1.0 + 3.5 * rows
        labels[unit.unit_id] = {"number": number, "unit_id": unit.unit_id, "text": text, "height_mm": height}
    return labels


@dataclass(frozen=True)
class _Lanes:
    x_ruler: float
    x_formation: float
    x_log: float
    x_lith_text: float
    x_desc: float
    x_end: float
    ruler_w: float
    formation_w: float
    log_w: float
    lith_text_w: float
    desc_w: float
    label_width: float
    total_width_mm: float


def _place_lanes(cfg, thin_beds):
    ruler_w, formation_w, log_w, lith_text_w, desc_w, note_w = _column_widths(cfg, bool(thin_beds))
    total_width_mm = ruler_w + formation_w + log_w + lith_text_w + desc_w + note_w
    right_limit = cfg.page_width_mm - cfg.margin_mm
    x_ruler = max(cfg.margin_mm, min(cfg.origin_x, right_limit - total_width_mm))
    x_formation = x_ruler + ruler_w
    x_log = x_formation + formation_w
    x_lith_text = x_log + log_w
    x_desc = x_lith_text + lith_text_w
    x_end = x_desc + desc_w
    label_width = note_w - 7.0
    return _Lanes(x_ruler, x_formation, x_log, x_lith_text, x_desc, x_end,
                  ruler_w, formation_w, log_w, lith_text_w, desc_w, label_width, total_width_mm)


def _bed_colors(units):
    warnings = []
    swatches = {}
    first_color = {}
    colors = []
    for unit in units:
        key = unit.lithology.strip()
        color = get_lithology_color(key, unit.fill_color_rgb)
        colors.append(color)
        swatches[key, color] = None
        if first_color.setdefault(key, color) != color:
            warning = f"Conflicting fill colors for {key}. Each distinct color has its own legend entry."
            if warning not in warnings:
                warnings.append(warning)
    return colors, swatches, warnings


@dataclass(frozen=True)
class _ColumnLayout:
    lanes: _Lanes
    origin_y: float
    y_top_base: float
    total_height_mm: float
    body_height: float
    steps: int
    heights: np.ndarray
    y_tops: np.ndarray
    y_bottoms: np.ndarray
    strokes: np.ndarray
    colors: list
    swatches: dict
    legend_columns: int
    legend_h: float
    callouts: dict
    note_positions: list
    warnings: list


def _place_beds(cfg, units):
    # Calculate global depth bounds
    min_depth = units[0].top_depth
    max_depth = units[-1].bottom_depth
    total_depth_range = max_depth - min_depth
    if not math.isfinite(total_depth_range) or total_depth_range <= 0:
        raise ValueError(f"Invalid depth range: min={min_depth}, max={max_depth}")
    steps = _ruler_steps(min_depth, max_depth, cfg.ruler_tick_interval) if cfg.show_ruler else 0

    scale = cfg.scale_mm_per_unit
    total_height_mm = total_depth_range * scale
    # Subtract before converting very large integer datums to double. Even
    # an exactly measured one-metre bed would otherwise disappear at 1e20.
    if max(abs(min_depth), abs(max_depth)) >= 2**53:
        offsets = np.asarray([u.top_depth - min_depth for u in units], dtype=float)
        thickness = np.asarray([u.bottom_depth - u.top_depth for u in units], dtype=float)
    else:
        tops = np.asarray([u.top_depth for u in units], dtype=float)
        offsets = tops - min_depth
        thickness = np.asarray([u.bottom_depth for u in units], dtype=float) - tops
    with np.errstate(over="ignore"):
        heights = thickness * scale
    if not math.isfinite(total_height_mm) or not np.isfinite(heights).all() or heights.min() <= 0:
        raise ValueError("Each bed must have a finite positive height at this scale")
    thin_indices = np.flatnonzero(heights < 3.0).tolist()
    thin_beds = [units[i] for i in thin_indices]
    lanes = _place_lanes(cfg, thin_beds)
    total_width_mm = lanes.total_width_mm
    label_width = lanes.label_width
    callouts = _thin_bed_labels(thin_beds, label_width)
    body_height = max(total_height_mm, sum(note["height_mm"] + 1.0 for note in callouts.values()))
    colors, swatches, warnings = _bed_colors(units)
    legend_columns = min(len(swatches), max(1, int(total_width_mm // 45.0)))
    legend_h = 8.0 + 6.0 * math.ceil(len(swatches) / legend_columns)
    header_space = cfg.header_height_mm + 4.0 if cfg.show_header else 0.0
    required_height = header_space + body_height + (5.0 + legend_h if cfg.show_legend else 0.0)
    origin_y = max(cfg.margin_mm, min(cfg.origin_y, cfg.page_height_mm - cfg.margin_mm - required_height))
    if required_height > cfg.page_height_mm - 2 * cfg.margin_mm:
        warnings.append("Column exceeds the available page height at the requested scale. "
                        "Increase page_height_mm or reduce scale_mm_per_unit.")
    y_top_base = origin_y + header_space
    y_tops = y_top_base + offsets * scale
    y_bottoms = y_tops + heights
    invalid = np.flatnonzero(y_bottoms <= y_tops)
    if invalid.size:
        raise ValueError(f"Unit {units[invalid[0]].unit_id} height is not representable in page coordinates")
    # Keep strokes on adjacent thick units narrow enough to reveal the true contact.
    strokes = heights.copy()
    strokes[1:] = np.minimum(strokes[1:], heights[:-1])
    strokes[:-1] = np.minimum(strokes[:-1], heights[1:])
    strokes /= 4.0
    note_items = [(float(y_tops[i] + heights[i] / 2), callouts[units[i].unit_id]["height_mm"])
                  for i in thin_indices]
    note_positions = list(resolve_1d_vertical_labels(
        note_items, min_y=y_top_base, max_y=y_top_base + body_height, gap_mm=1.0,
    ))
    return _ColumnLayout(
        lanes, origin_y, y_top_base, total_height_mm, body_height, steps,
        heights, y_tops, y_bottoms, strokes, colors, swatches, legend_columns,
        legend_h, callouts, note_positions, warnings,
    )
