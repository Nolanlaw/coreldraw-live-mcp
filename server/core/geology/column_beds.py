"""Formation, stepped profile and lithology cells."""
from __future__ import annotations

from .column_scale import get_profile_width_factor


def _draw_bed(builder, cfg, lanes, idx, unit, unit_h, unit_y_top, unit_y_bottom,
              max_stroke, color, layer_grid, layer_log, layer_text):
    edge_width = min(0.2, max_stroke)

    # A. Formation Lane
    builder.add_rectangle(
        x=lanes.x_formation,
        y=unit_y_top,
        width=lanes.formation_w,
        height=unit_h,
        layer=layer_grid,
        fill_rgb=(248, 248, 248),
        outline_width_mm=edge_width,
        outline_rgb=(140, 140, 140),
    )
    if unit.formation and unit_h >= 3.0:
        builder.add_text(
            x=lanes.x_formation + 1.0,
            y=unit_y_top + 1.0,
            width=lanes.formation_w - 2.0,
            height=min(unit_h - 1.0, 5.0),
            text=unit.formation,
            font_size_pt=7.0,
            bold=True,
            layer=layer_text,
        )

    # B. Lithology Graphic Log Lane (with profile width)
    factor = get_profile_width_factor(unit)
    active_log_w = lanes.log_w * factor

    # Background guide cell
    builder.add_rectangle(
        x=lanes.x_log,
        y=unit_y_top,
        width=lanes.log_w,
        height=unit_h,
        layer=layer_grid,
        fill_rgb=(255, 255, 255),
        outline_width_mm=min(0.15, edge_width),
        outline_rgb=(210, 210, 210),
    )
    # Weathering / grain-size stepped lithology polygon
    log_poly = [
        (lanes.x_log, unit_y_top),
        (lanes.x_log + active_log_w, unit_y_top),
        (lanes.x_log + active_log_w, unit_y_bottom),
        (lanes.x_log, unit_y_bottom),
        (lanes.x_log, unit_y_top),
    ]
    builder.add_polyline(
        points=log_poly,
        closed=True,
        layer=layer_log,
        fill_rgb=color,
        outline_width_mm=min(0.3, max_stroke),
        outline_rgb=(40, 40, 40),
        name=f"{cfg.layer_prefix}_Unit_{idx+1}_{unit.unit_id}",
    )

    # C. Lithology Name & Thickness Lane
    builder.add_rectangle(
        x=lanes.x_lith_text,
        y=unit_y_top,
        width=lanes.lith_text_w,
        height=unit_h,
        layer=layer_grid,
        fill_rgb=(255, 255, 255),
        outline_width_mm=edge_width,
        outline_rgb=(160, 160, 160),
    )
    th_text = f"{unit.lithology} ({unit.thickness:.8g} {unit.depth_unit})"
    if unit_h >= 3.0:
        builder.add_text(
            x=lanes.x_lith_text + 1.0,
            y=unit_y_top + 1.0,
            width=lanes.lith_text_w - 2.0,
            height=min(unit_h - 1.0, 5.0),
            text=th_text,
            font_size_pt=6.5,
            layer=layer_text,
        )

    # D. Description Lane
    builder.add_rectangle(
        x=lanes.x_desc,
        y=unit_y_top,
        width=lanes.desc_w,
        height=unit_h,
        layer=layer_grid,
        fill_rgb=(255, 255, 255),
        outline_width_mm=edge_width,
        outline_rgb=(160, 160, 160),
    )
    if unit.description and unit_h >= 3.0:
        builder.add_text(
            x=lanes.x_desc + 1.0,
            y=unit_y_top + 1.0,
            width=lanes.desc_w - 2.0,
            height=unit_h - 1.0,
            text=unit.description,
            font_size_pt=6.5,
            layer=layer_text,
            is_artistic=False,
        )
    return lanes.x_log + active_log_w
