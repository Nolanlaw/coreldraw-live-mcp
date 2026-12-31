"""Scale, grid, labels and axes."""
from __future__ import annotations

import numpy as np
import math


def _log_limits(cfg, plotted):
    valid = plotted[np.isfinite(plotted)]

    # Determine Y-axis logarithmic range
    if valid.size:
        data_min = float(valid.min())
        data_max = float(valid.max())
        data_log_min, data_log_max = math.log10(data_min), math.log10(data_max)
        calc_log_min = math.floor(data_log_min)
        calc_log_max = math.ceil(data_log_max)
        # Keep at least two decades and give the tighter side room first. A
        # constant normalized series should not sit on the bottom axis.
        while calc_log_max - calc_log_min < 2:
            lower_tighter = data_log_min-calc_log_min <= calc_log_max-data_log_max
            if lower_tighter and calc_log_min > -300:
                calc_log_min -= 1
            elif calc_log_max < 300:
                calc_log_max += 1
            else:
                calc_log_min -= 1
    else:
        calc_log_min = -1.0  # 0.1
        calc_log_max = 3.0   # 1000

    log_min = float(cfg.log_min if cfg.log_min is not None else calc_log_min)
    log_max = float(cfg.log_max if cfg.log_max is not None else calc_log_max)
    if not math.isfinite(log_min) or not math.isfinite(log_max) or log_max-log_min>40 or min(log_min,log_max)<-300 or max(log_min,log_max)>300:
        raise ValueError('Logarithmic limits must be within -300..300 and span at most40 decades')
    if valid.size and not log_min <= data_log_min <= data_log_max <= log_max:
        raise ValueError('Requested logarithmic limits exclude measured values; expand the limits')
    log_range = log_max - log_min
    if log_range <= 0:
        log_max = log_min + 2.0
        log_range = 2.0
    return log_min, log_max, log_range


def _draw_frame(builder, cfg, ref, layer_axes, layer_grid, layer_text, log_min, log_max, log_range):
    # Title
    builder.add_text(
        x=cfg.origin_x,
        y=cfg.origin_y - 12.0,
        width=cfg.plot_width_mm,
        height=7.0,
        text=cfg.title,
        font_size_pt=12.0,
        bold=True,
        layer=layer_text,
        name=f"{cfg.layer_prefix}_MainTitle",
    )

    # Outer Plot Boundary Box
    builder.add_rectangle(
        x=cfg.origin_x,
        y=cfg.origin_y,
        width=cfg.plot_width_mm,
        height=cfg.plot_height_mm,
        layer=layer_axes,
        fill_rgb=None,
        outline_width_mm=0.35,
        outline_rgb=(0, 0, 0),
    )

    def norm_to_y(val: float) -> float:
        log_v = math.log10(val)
        frac = (log_v - log_min) / log_range
        # Page Y increases downward, so 1.0 (top) corresponds to min Y
        return cfg.origin_y + cfg.plot_height_mm * (1.0 - frac)

    # 2. Logarithmic Horizontal Grid Lines and Labels
    cur_power = int(math.floor(log_min))
    max_power = int(math.ceil(log_max))
    while cur_power <= max_power:
        val = 10.0 ** cur_power
        y_pos = norm_to_y(val)
        if cfg.origin_y - 1e-4 <= y_pos <= cfg.origin_y + cfg.plot_height_mm + 1e-4:
            # Major grid line
            builder.add_line(
                start=(cfg.origin_x, y_pos),
                end=(cfg.origin_x + cfg.plot_width_mm, y_pos),
                layer=layer_grid,
                outline_width_mm=0.15,
                outline_rgb=(210, 210, 210),
            )
            # Tick on left border
            builder.add_line(
                start=(cfg.origin_x - 2.0, y_pos),
                end=(cfg.origin_x, y_pos),
                layer=layer_axes,
                outline_width_mm=0.25,
                outline_rgb=(0, 0, 0),
            )
            # Label
            lbl = f"{val:g}"
            builder.add_text(
                x=cfg.origin_x - 14.0,
                y=y_pos - 2.0,
                width=11.0,
                height=4.0,
                text=lbl,
                font_size_pt=7.0,
                layer=layer_text,
            )
        cur_power += 1

    # Normalization caption stays horizontal below the title: the original
    # left-side 30 mm box clipped ordinary reference names and crossed ticks.
    y_axis_label = f"Sample / {ref['convention']} ({ref['unit']})"
    builder.add_text(
        x=cfg.origin_x,
        y=cfg.origin_y - 5.0,
        width=cfg.plot_width_mm,
        height=5.0,
        text=y_axis_label,
        font_size_pt=8.0,
        bold=True,
        layer=layer_text,
    )


def _draw_axes(builder, cfg, ref, elements, plotted, layer_axes, layer_grid, layer_text):
    log_min, log_max, log_range = _log_limits(cfg, plotted)
    _draw_frame(builder, cfg, ref, layer_axes, layer_grid, layer_text, log_min, log_max, log_range)
    # 3. Element Columns (X-coordinates)
    num_elements = len(elements)
    dx = cfg.plot_width_mm / max(num_elements - 1, 1) if num_elements > 1 else cfg.plot_width_mm
    elem_x_coords = (cfg.origin_x + np.arange(num_elements) * dx).tolist()
    y_coords = (cfg.origin_y + cfg.plot_height_mm * (1.0 - (np.log10(plotted) - log_min) / log_range)).tolist()
    tick_font_pt = 6.0 if num_elements > 20 else 7.5

    for elem, ex in zip(elements, elem_x_coords):

        # Vertical grid line
        builder.add_line(
            start=(ex, cfg.origin_y),
            end=(ex, cfg.origin_y + cfg.plot_height_mm),
            layer=layer_grid,
            outline_width_mm=0.15,
            outline_rgb=(225, 225, 225),
        )
        # Bottom tick
        builder.add_line(
            start=(ex, cfg.origin_y + cfg.plot_height_mm),
            end=(ex, cfg.origin_y + cfg.plot_height_mm + 2.0),
            layer=layer_axes,
            outline_width_mm=0.25,
            outline_rgb=(0, 0, 0),
        )
        # Element label
        # Artistic text uses the box's left edge as its anchor. Approximate
        # the short Latin element name's half-width so the visible label sits
        # under its tick; compact spider plots need a smaller type size.
        half_label_mm = len(elem) * tick_font_pt * 25.4 / 72.0 * 0.6 / 2.0
        builder.add_text(
            x=ex - half_label_mm,
            y=cfg.origin_y + cfg.plot_height_mm + 3.0,
            width=7.0,
            height=4.5,
            text=elem,
            font_size_pt=tick_font_pt,
            bold=True,
            layer=layer_text,
        )

    return elem_x_coords, y_coords, log_min, log_max
