"""Geological stratigraphic column log computation and CorelDRAW plan generation.

Provides:
- Multi-lane editable stratigraphic graphic log (Depth ruler, Formation, Lithology log, Thickness, Description).
- Grain-size / weathering-resistance profile width modeling.
- Editable default lithology colors; no claim of a mandatory mapping standard.
- Automatic lithology legend swatches.
- Fully validated native editable CorelDRAW BATCH operations (rectangles, polygons, curves, text, layers).
"""
from __future__ import annotations
from dataclasses import asdict

from typing import Any

from .models import StratigraphicColumnConfig, StratigraphicUnit, GeologyBatchPlan
from .plan_builder import GeologyPlanBuilder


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
        return override
    lith_key = lithology.strip().lower()
    # Prefer the specific rock name over an embedded shorter name, e.g. a
    # claystone must not inherit the generic clay swatch.
    names={**{key:key for key in DEFAULT_LITHOLOGY_COLORS}, **CHINESE_LITHOLOGY_ALIASES}
    for key in sorted(names, key=len, reverse=True):
        if key in lith_key:
            return DEFAULT_LITHOLOGY_COLORS[names[key]]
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


def build_stratigraphic_column_plan(
    units: list[StratigraphicUnit],
    config: StratigraphicColumnConfig | None = None,
) -> GeologyBatchPlan:
    """Build a validated CorelDRAW batch operation plan for an editable stratigraphic log.

    Layout lanes:
    [Depth Ruler] [Formation] [Graphic Lithology Log] [Thickness & Lithology] [Description]
    Followed by an editable lithology legend.
    """
    cfg = config or StratigraphicColumnConfig()
    if not units:
        raise ValueError("Cannot render a stratigraphic column without units")
    if len({u.unit_id for u in units})!=len(units):raise ValueError('Stratigraphic unit IDs must be unique')
    if any(u.depth_unit!=cfg.depth_unit for u in units):raise ValueError('Convert depth units explicitly before plotting one column')
    units=sorted(units,key=lambda u:u.top_depth)
    if any(b.top_depth<a.bottom_depth for a,b in zip(units,units[1:])):
        raise ValueError('Stratigraphic intervals overlap')

    builder = GeologyPlanBuilder(layer_prefix=cfg.layer_prefix)
    layer_grid = builder.ensure_layer(f"{cfg.layer_prefix}_Grid")
    layer_log = builder.ensure_layer(f"{cfg.layer_prefix}_Log")
    layer_text = builder.ensure_layer(f"{cfg.layer_prefix}_Text")
    layer_legend = builder.ensure_layer(f"{cfg.layer_prefix}_Legend")

    # Calculate global depth bounds
    min_depth = min(u.top_depth for u in units)
    max_depth = max(u.bottom_depth for u in units)
    total_depth_range = max_depth - min_depth
    if total_depth_range <= 0:
        raise ValueError(f"Invalid depth range: min={min_depth}, max={max_depth}")
    if cfg.show_ruler and total_depth_range/cfg.ruler_tick_interval>10000:
        raise ValueError('The requested depth ruler exceeds10000 ticks; increase the tick interval')

    scale = cfg.scale_mm_per_unit
    total_height_mm = total_depth_range * scale

    # Layout column lane widths (mm)
    # CorelDRAW 2019 measures the default bold 7.5 pt "Depth (m)" at
    # 14.1488 mm; leave room for that header and the alternative ft unit.
    ruler_w = 20.0 if cfg.show_ruler else 0.0
    formation_w = 26.0
    log_w = cfg.column_width_mm
    lith_text_w = 28.0
    desc_w = 42.0

    x_ruler = cfg.origin_x
    x_formation = x_ruler + ruler_w
    x_log = x_formation + formation_w
    x_lith_text = x_log + log_w
    x_desc = x_lith_text + lith_text_w
    total_width_mm = ruler_w + formation_w + log_w + lith_text_w + desc_w

    y_top_base = cfg.origin_y
    if cfg.show_header:
        y_top_base += cfg.header_height_mm + 4.0

    # 1. Title and Lane Headers
    if cfg.show_header:
        builder.add_text(
            x=cfg.origin_x,
            y=cfg.origin_y,
            width=total_width_mm,
            height=6.0,
            text=cfg.title,
            font_size_pt=12.0,
            bold=True,
            layer=layer_text,
            name=f"{cfg.layer_prefix}_MainTitle",
        )

        header_y = cfg.origin_y + 8.0
        header_h = cfg.header_height_mm - 8.0

        headers = []
        if cfg.show_ruler:
            headers.append((x_ruler, ruler_w, f"Depth ({cfg.depth_unit})"))
        headers.extend([
            (x_formation, formation_w, "Formation"),
            (x_log, log_w, "Lithology Log"),
            (x_lith_text, lith_text_w, f"Lithology / Th ({cfg.depth_unit})"),
            (x_desc, desc_w, "Description"),
        ])

        for hx, hw, htitle in headers:
            builder.add_rectangle(
                x=hx,
                y=header_y,
                width=hw,
                height=header_h,
                layer=layer_grid,
                fill_rgb=(240, 240, 240),
                outline_width_mm=0.25,
                outline_rgb=(100, 100, 100),
            )
            builder.add_text(
                x=hx + 1.0,
                y=header_y + 1.5,
                width=hw - 2.0,
                height=header_h - 2.0,
                text=htitle,
                font_size_pt=7.5,
                bold=True,
                layer=layer_text,
            )

    # 2. Depth Ruler Lane
    if cfg.show_ruler:
        # Outer ruler background / axis
        builder.add_rectangle(
            x=x_ruler,
            y=y_top_base,
            width=ruler_w,
            height=total_height_mm,
            layer=layer_grid,
            fill_rgb=(250, 250, 250),
            outline_width_mm=0.25,
            outline_rgb=(120, 120, 120),
        )
        # Ruler ticks & labels
        interval = cfg.ruler_tick_interval if cfg.ruler_tick_interval > 0 else 1.0
        cur_depth = min_depth
        while cur_depth <= max_depth + 1e-6:
            y_tick = y_top_base + (cur_depth - min_depth) * scale
            # Tick line extending from right border of ruler lane
            builder.add_line(
                start=(x_ruler + ruler_w - 3.5, y_tick),
                end=(x_ruler + ruler_w, y_tick),
                layer=layer_grid,
                outline_width_mm=0.2,
                outline_rgb=(80, 80, 80),
            )
            # Tick label
            lbl_txt = f"{cur_depth:.8g}"
            builder.add_text(
                x=x_ruler + 1.0,
                y=y_tick - 1.5,
                width=ruler_w - 5.0,
                height=3.5,
                text=lbl_txt,
                font_size_pt=6.5,
                layer=layer_text,
            )
            cur_depth += interval

    # 3. Units Layout
    for idx, unit in enumerate(units):
        unit_y_top = y_top_base + (unit.top_depth - min_depth) * scale
        unit_y_bottom = y_top_base + (unit.bottom_depth - min_depth) * scale
        unit_h = max(unit_y_bottom - unit_y_top, 0.5)

        # A. Formation Lane
        builder.add_rectangle(
            x=x_formation,
            y=unit_y_top,
            width=formation_w,
            height=unit_h,
            layer=layer_grid,
            fill_rgb=(248, 248, 248),
            outline_width_mm=0.2,
            outline_rgb=(140, 140, 140),
        )
        if unit.formation and unit_h >= 3.0:
            builder.add_text(
                x=x_formation + 1.0,
                y=unit_y_top + 1.0,
                width=formation_w - 2.0,
                height=min(unit_h - 1.0, 5.0),
                text=unit.formation,
                font_size_pt=7.0,
                bold=True,
                layer=layer_text,
            )

        # B. Lithology Graphic Log Lane (with profile width)
        factor = get_profile_width_factor(unit)
        active_log_w = log_w * factor
        color = get_lithology_color(unit.lithology, unit.fill_color_rgb)

        # Background guide cell
        builder.add_rectangle(
            x=x_log,
            y=unit_y_top,
            width=log_w,
            height=unit_h,
            layer=layer_grid,
            fill_rgb=(255, 255, 255),
            outline_width_mm=0.15,
            outline_rgb=(210, 210, 210),
        )
        # Weathering / grain-size stepped lithology polygon
        log_poly = [
            (x_log, unit_y_top),
            (x_log + active_log_w, unit_y_top),
            (x_log + active_log_w, unit_y_bottom),
            (x_log, unit_y_bottom),
            (x_log, unit_y_top),
        ]
        builder.add_polyline(
            points=log_poly,
            closed=True,
            layer=layer_log,
            fill_rgb=color,
            outline_width_mm=0.3,
            outline_rgb=(40, 40, 40),
            name=f"{cfg.layer_prefix}_Unit_{idx+1}_{unit.unit_id}",
        )

        # C. Lithology Name & Thickness Lane
        builder.add_rectangle(
            x=x_lith_text,
            y=unit_y_top,
            width=lith_text_w,
            height=unit_h,
            layer=layer_grid,
            fill_rgb=(255, 255, 255),
            outline_width_mm=0.2,
            outline_rgb=(160, 160, 160),
        )
        th_text = f"{unit.lithology} ({unit.thickness:.8g} {unit.depth_unit})"
        if unit_h >= 3.0:
            builder.add_text(
                x=x_lith_text + 1.0,
                y=unit_y_top + 1.0,
                width=lith_text_w - 2.0,
                height=min(unit_h - 1.0, 5.0),
                text=th_text,
                font_size_pt=6.5,
                layer=layer_text,
            )

        # D. Description Lane
        builder.add_rectangle(
            x=x_desc,
            y=unit_y_top,
            width=desc_w,
            height=unit_h,
            layer=layer_grid,
            fill_rgb=(255, 255, 255),
            outline_width_mm=0.2,
            outline_rgb=(160, 160, 160),
        )
        if unit.description and unit_h >= 3.0:
            builder.add_text(
                x=x_desc + 1.0,
                y=unit_y_top + 1.0,
                width=desc_w - 2.0,
                height=unit_h - 1.0,
                text=unit.description,
                font_size_pt=6.5,
                layer=layer_text,
                is_artistic=False,
            )

    # 4. Lithology Legend (if requested)
    if cfg.show_legend:
        legend_x = x_desc + desc_w + 8.0
        legend_y = y_top_base
        legend_w = 45.0

        # Collect unique lithologies
        unique_liths: dict[str, tuple[int, int, int]] = {}
        for u in units:
            key = u.lithology.strip()
            if key not in unique_liths:
                unique_liths[key] = get_lithology_color(key, u.fill_color_rgb)

        legend_h = 8.0 + len(unique_liths) * 6.5
        # Legend box
        builder.add_rectangle(
            x=legend_x,
            y=legend_y,
            width=legend_w,
            height=legend_h,
            layer=layer_legend,
            fill_rgb=(250, 250, 250),
            outline_width_mm=0.25,
            outline_rgb=(100, 100, 100),
        )
        builder.add_text(
            x=legend_x + 2.0,
            y=legend_y + 1.5,
            width=legend_w - 4.0,
            height=4.5,
            text="Lithology Legend",
            font_size_pt=7.5,
            bold=True,
            layer=layer_legend,
        )

        for i, (lith_name, rgb) in enumerate(unique_liths.items()):
            swatch_y = legend_y + 7.0 + i * 6.0
            builder.add_rectangle(
                x=legend_x + 3.0,
                y=swatch_y,
                width=6.0,
                height=4.5,
                layer=layer_legend,
                fill_rgb=rgb,
                outline_width_mm=0.2,
                outline_rgb=(60, 60, 60),
            )
            builder.add_text(
                x=legend_x + 11.0,
                y=swatch_y + 0.5,
                width=legend_w - 13.0,
                height=4.0,
                text=lith_name,
                font_size_pt=6.5,
                layer=layer_legend,
            )

    return builder.build(
        description=f"Stratigraphic column: {cfg.title} ({min_depth} to {max_depth} {cfg.depth_unit})",
        metadata={
            "domain": "stratigraphy",
            "units_count": len(units),
            "min_depth": min_depth,
            "max_depth": max_depth,
            "depth_unit": cfg.depth_unit,
            "scale_mm_per_unit": scale,
            "units": [asdict(unit) for unit in units],
        },
    )
