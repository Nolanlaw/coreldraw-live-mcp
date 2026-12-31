"""Title, lanes and ruler ticks."""
from __future__ import annotations




def _draw_headers(builder, cfg, units, layout, layer_grid, layer_text):
    lanes = layout.lanes
    min_depth = units[0].top_depth
    total_depth_range = units[-1].bottom_depth - min_depth
    scale = cfg.scale_mm_per_unit
    # 1. Title and Lane Headers
    if cfg.show_header:
        builder.add_text(
            x=lanes.x_ruler,
            y=layout.origin_y,
            width=lanes.total_width_mm,
            height=6.0,
            text=cfg.title,
            font_size_pt=12.0,
            bold=True,
            layer=layer_text,
            name=f"{cfg.layer_prefix}_MainTitle",
        )

        header_y = layout.origin_y + 8.0
        header_h = cfg.header_height_mm - 8.0

        headers = []
        if cfg.show_ruler:
            headers.append((lanes.x_ruler, lanes.ruler_w, f"Depth ({cfg.depth_unit})"))
        headers.extend([
            (lanes.x_formation, lanes.formation_w, "Formation"),
            (lanes.x_log, lanes.log_w, "Lithology Log"),
            (lanes.x_lith_text, lanes.lith_text_w, f"Lithology / Th ({cfg.depth_unit})"),
            (lanes.x_desc, lanes.desc_w, "Description"),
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
            x=lanes.x_ruler,
            y=layout.y_top_base,
            width=lanes.ruler_w,
            height=layout.total_height_mm,
            layer=layer_grid,
            fill_rgb=(250, 250, 250),
            outline_width_mm=0.25,
            outline_rgb=(120, 120, 120),
        )
        # Ruler ticks & labels
        for index in range(layout.steps + 1):
            offset = min(index * cfg.ruler_tick_interval, total_depth_range)
            cur_depth = min_depth + offset
            y_tick = layout.y_top_base + offset * scale
            # Tick line extending from right border of ruler lane
            builder.add_line(
                start=(lanes.x_ruler + lanes.ruler_w - 3.5, y_tick),
                end=(lanes.x_ruler + lanes.ruler_w, y_tick),
                layer=layer_grid,
                outline_width_mm=0.2,
                outline_rgb=(80, 80, 80),
            )
            # Tick label
            lbl_txt = f"{cur_depth:.8g}"
            builder.add_text(
                x=lanes.x_ruler + 1.0,
                y=y_tick - 1.5,
                width=lanes.ruler_w - 5.0,
                height=3.5,
                text=lbl_txt,
                font_size_pt=6.5,
                layer=layer_text,
            )
