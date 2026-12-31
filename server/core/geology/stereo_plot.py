"""Drawing primitives for projected stereonet frames, features and legends."""
from __future__ import annotations

import math


def _draw_frame(builder, cfg, layer_grid, layer_axes, layer_text, grid_radii):
    cx = cfg.origin_x
    cy = cfg.origin_y
    r = cfg.radius_mm

    # Title
    proj_name = "Schmidt Equal-Area" if cfg.projection == "equal_area" else "Wulff Equal-Angle"
    title = cfg.title if cfg.title is not None else f"Stereonet ({proj_name}, {cfg.hemisphere.title()} Hemisphere)"
    title_width = max(r * 2, 106.0)
    builder.add_text(
        x=max(0.0, cx - title_width / 2),
        y=cy - r - 12.0,
        width=title_width,
        height=6.5,
        text=title,
        font_size_pt=11.0,
        bold=True,
        layer=layer_text,
        name=f"{cfg.layer_prefix}_MainTitle",
    )

    # 1. Primitive Circle (Stereonet boundary)
    builder.add_circle(
        cx=cx,
        cy=cy,
        radius=r,
        layer=layer_axes,
        fill_rgb=None,
        outline_width_mm=0.35,
        outline_rgb=(0, 0, 0),
        name=f"{cfg.layer_prefix}_PrimitiveCircle",
    )

    # 2. Reference Grid (if requested)
    if cfg.show_grid:
        # Concentric dip circles at 30 deg and 60 deg
        for sub_r in grid_radii:
            builder.add_circle(
                cx=cx,
                cy=cy,
                radius=sub_r,
                layer=layer_grid,
                fill_rgb=None,
                outline_width_mm=0.15,
                outline_rgb=(220, 220, 220),
            )

    # Center cross
    cross_sz = 2.5
    builder.add_line(
        start=(cx - cross_sz, cy),
        end=(cx + cross_sz, cy),
        layer=layer_axes,
        outline_width_mm=0.25,
        outline_rgb=(100, 100, 100),
    )
    builder.add_line(
        start=(cx, cy - cross_sz),
        end=(cx, cy + cross_sz),
        layer=layer_axes,
        outline_width_mm=0.25,
        outline_rgb=(100, 100, 100),
    )

    # Cardinal Ticks and Labels
    cardinals = [
        ("N", 0.0, 0.0, -r, 0.0, -3.5),
        ("E", 90.0, r, 0.0, 2.5, -1.5),
        ("S", 180.0, 0.0, r, 0.0, 2.0),
        ("W", 270.0, -r, 0.0, -4.5, -1.5),
    ]
    for lbl, angle, tx, ty, off_x, off_y in cardinals:
        # Tick line
        rad = math.radians(angle)
        builder.add_line(
            start=(cx + (r - 2.0) * math.sin(rad), cy - (r - 2.0) * math.cos(rad)),
            end=(cx + r * math.sin(rad), cy - r * math.cos(rad)),
            layer=layer_axes,
            outline_width_mm=0.3,
            outline_rgb=(0, 0, 0),
        )
        # Cardinal letter
        builder.add_text(
            x=cx + tx + off_x - 2.0,
            y=cy + ty + off_y - 1.5,
            width=5.0,
            height=4.0,
            text=lbl,
            font_size_pt=8.0,
            bold=True,
            layer=layer_text,
        )
    return title


def _draw_features(builder, cfg, features, layer_features, poles, paths, pole_points, line_points):
    cx = cfg.origin_x
    cy = cfg.origin_y
    r = cfg.radius_mm
    # 3. Plot Structural Features
    feature_summaries = []
    legend = []
    for feat in features:
        stroke = feat.stroke_rgb
        marker_c = feat.marker_rgb
        draw_curve = feat.feature_type == "plane" and cfg.plot_great_circles
        draw_marker = feat.feature_type == "lineation" or cfg.plot_poles

        # Handle planes: Great circle and/or pole
        if feat.feature_type == "plane":
            dip = feat.dip
            if dip is None or (feat.strike is None and feat.dip_direction is None):
                continue
            strike, p_trend, p_plunge = next(poles)

            # Great Circle
            if draw_curve and dip == 0:
                builder.add_circle(
                    cx, cy, r, layer=layer_features, outline_width_mm=0.35, outline_rgb=stroke,
                    name=f"{cfg.layer_prefix}_{feat.feature_id}_gc",
                )
            elif draw_curve:
                builder.add_polyline(
                    points=next(paths).tolist(),
                    closed=False,
                    layer=layer_features,
                    fill_rgb=None,
                    outline_width_mm=0.35,
                    outline_rgb=stroke,
                    name=f"{cfg.layer_prefix}_{feat.feature_id}_gc",
                )

            # Pole to plane
            if draw_marker:
                pole_x, pole_y = next(pole_points)
                builder.add_circle(
                    cx=pole_x,
                    cy=pole_y,
                    radius=1.0,
                    layer=layer_features,
                    fill_rgb=marker_c,
                    outline_width_mm=0.2,
                    outline_rgb=(0, 0, 0),
                    name=f"{cfg.layer_prefix}_{feat.feature_id}_pole",
                )

            feature_summaries.append({
                "feature_id": feat.feature_id,
                "type": "plane",
                "strike": strike,
                "dip": dip,
                "pole_trend": p_trend,
                "pole_plunge": p_plunge,
                "label": feat.label,
            })

        # Handle lineations / poles directly specified
        elif feat.feature_type in ("lineation", "pole"):
            trend = feat.trend
            plunge = feat.plunge
            if trend is None or plunge is None:
                continue
            if draw_marker:
                line_x, line_y = next(line_points)
                builder.add_circle(
                    line_x, line_y, 1.0, layer=layer_features, fill_rgb=marker_c,
                    outline_width_mm=0.2, outline_rgb=(0, 0, 0),
                    name=f"{cfg.layer_prefix}_{feat.feature_id}_pt",
                )
            feature_summaries.append({
                "feature_id": feat.feature_id,
                "type": feat.feature_type,
                "trend": trend,
                "plunge": plunge,
                "label": feat.label,
            })

        if draw_curve or draw_marker:
            legend.append((feat, draw_curve, draw_marker))
    return feature_summaries, legend


def _draw_legend(builder, cfg, legend):
    cx = cfg.origin_x
    cy = cfg.origin_y
    r = cfg.radius_mm
    # 4. Legend
    if legend:
        layer_legend = builder.ensure_layer(f"{cfg.layer_prefix}_Legend")
        leg_x = cx + r + 10.0
        leg_y = cy - r
        leg_w = 46.0
        leg_h = 8.0 + len(legend) * 5.5

        builder.add_rectangle(
            x=leg_x,
            y=leg_y,
            width=leg_w,
            height=leg_h,
            layer=layer_legend,
            fill_rgb=(250, 250, 250),
            outline_width_mm=0.25,
            outline_rgb=(120, 120, 120),
        )
        builder.add_text(
            x=leg_x + 2.0,
            y=leg_y + 1.5,
            width=leg_w - 4.0,
            height=4.0,
            text="Structures",
            font_size_pt=7.5,
            bold=True,
            layer=layer_legend,
        )
        for i, (feat, draw_curve, draw_marker) in enumerate(legend):
            fy = leg_y + 6.5 + i * 5.5
            if draw_curve:
                builder.add_line(
                    start=(leg_x + 3.0, fy + 2.0),
                    end=(leg_x + 9.0, fy + 2.0),
                    layer=layer_legend,
                    outline_width_mm=0.35,
                    outline_rgb=feat.stroke_rgb,
                )
            if draw_marker:
                builder.add_circle(
                    leg_x + 6.0, fy + 2.0, 0.9, layer=layer_legend,
                    fill_rgb=feat.marker_rgb, outline_width_mm=0.15, outline_rgb=(0, 0, 0),
                )
            lbl_txt = feat.label or feat.feature_id
            builder.add_text(
                x=leg_x + 11.0,
                y=fy,
                width=leg_w - 13.0,
                height=4.0,
                text=lbl_txt,
                font_size_pt=6.5,
                layer=layer_legend,
            )
