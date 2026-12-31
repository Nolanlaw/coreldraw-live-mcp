"""Curves, markers, legend and metadata."""
from __future__ import annotations

import math
import colorsys
from .models import GeologyBatchPlan, REESeriesConfig, SampleGeochem
from .plan_builder import GeologyPlanBuilder
from .ree_axes import _draw_axes
from .ree_normalize import _ANOMALIES, _anomaly_columns, _anomaly_matrix, _normalized_matrix, _records
from .ree_registry import REE_ORDER, ReferenceModelRegistry


_PALETTE = ((40, 80, 160), (213, 94, 0), (0, 130, 97), (177, 82, 144),
            (64, 152, 191), (215, 139, 0), (75, 66, 123), (50, 50, 50))
_MARKERS = ("circle", "square", "diamond", "triangle", "inverted_triangle")


def _sample_style(sample, index):
    if index < len(_PALETTE):
        color = _PALETTE[index]
    else:
        # Extend the palette by the golden angle without changing prior samples.
        hue = (index * (3 - math.sqrt(5)) / 2) % 1
        lightness = (.42, .33, .49)[index % 3]
        color = tuple(round(255 * v) for v in colorsys.hls_to_rgb(hue, lightness, .67))
    stroke, marker = tuple(sample.stroke_rgb), tuple(sample.marker_rgb)
    return {
        "stroke_rgb": color if stroke == _PALETTE[0] else stroke,
        "marker_rgb": color if marker == _PALETTE[0] else marker,
        "marker": _MARKERS[index % len(_MARKERS)],
    }


def _add_marker(builder, x, y, style, layer):
    options = dict(layer=layer, fill_rgb=style["marker_rgb"], outline_width_mm=0.15, outline_rgb=(20, 20, 20))
    shape = style["marker"]
    if shape == "circle":
        builder.add_circle(x, y, .75, **options)
    elif shape == "square":
        builder.add_rectangle(x - .7, y - .7, 1.4, 1.4, **options)
    else:
        if shape == "diamond":
            points = [(x, y - 1), (x + 1, y), (x, y + 1), (x - 1, y)]
        else:
            direction = 1 if shape == "triangle" else -1
            points = [(x, y - direction), (x + .9, y + .6 * direction), (x - .9, y + .6 * direction)]
        builder.add_polyline(points, closed=True, **options)


def _draw_samples(builder, cfg, layer_curves, elements, elem_x_coords, y_coords, samples, normalized, anomalies):
    # 4. Sample Curves and Markers
    sample_summaries = []
    unplotted = {}
    warnings = []
    element_set = set(elements)
    for idx, (sample, norm, anom, ys) in enumerate(zip(samples, normalized, anomalies, y_coords)):
        style = _sample_style(sample, idx)
        omitted = [e for e in sample.analytes if e not in element_set]
        if omitted:
            unplotted.update(dict.fromkeys(omitted))
            warnings.append(f"{sample.sample_id}: {cfg.reference_model} {cfg.diagram_type} "
                            f"cannot plot {', '.join(omitted)} on the selected element axis")

        # Partition valid points into contiguous segments (handling missing/censored gaps)
        segments: list[list[tuple[float, float]]] = []
        current_segment: list[tuple[float, float]] = []
        valid_points: list[tuple[float, float]] = []

        for x, y in zip(elem_x_coords, ys):
            if not math.isnan(y):
                pt = (x, y)
                current_segment.append(pt)
                valid_points.append(pt)
            else:
                if current_segment:
                    segments.append(current_segment)
                    current_segment = []
        if current_segment:
            segments.append(current_segment)

        # Render polyline segments
        for s_idx, seg in enumerate(segments):
            if len(seg) >= 2:
                builder.add_polyline(
                    points=seg,
                    closed=False,
                    layer=layer_curves,
                    fill_rgb=None,
                    outline_width_mm=0.35,
                    outline_rgb=style["stroke_rgb"],
                    name=f"{cfg.layer_prefix}_{sample.sample_id}_seg{s_idx+1}",
                )

        for px, py in valid_points:
            _add_marker(builder, px, py, style, layer_curves)

        sample_summaries.append({
            "sample_id": sample.sample_id,
            "unit": sample.unit,
            "rock_type": sample.rock_type,
            "style": style,
            "applicable_elements": [e for e in elements if e in sample.analytes],
            "unplotted_elements": omitted,
            "anomalies": anom,
            "valid_elements": len(valid_points),
            "total_elements": len(elements),
            "normalized": norm,
            "assays": {e:{'value':a.value,'censored':a.censored,'detection_limit':a.detection_limit,
                'raw':a.raw_str,'unit':a.unit or sample.unit} for e,a in sample.analytes.items()},
        })
    return sample_summaries, unplotted, warnings


def _draw_legend(builder, cfg, layer_legend, samples, sample_summaries):
    # 5. Legend
    if cfg.show_legend:
        # Wrap below the element labels, inside the plot's horizontal extent.
        leg_x = cfg.origin_x
        leg_y = cfg.origin_y + cfg.plot_height_mm + 10.0
        leg_w = cfg.plot_width_mm
        columns = min(len(samples), max(1, int(leg_w // 48.0)))
        entry_width = leg_w / columns
        leg_h = 8.0 + math.ceil(len(samples) / columns) * 5.5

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
            text="Samples",
            font_size_pt=7.5,
            bold=True,
            layer=layer_legend,
        )
        for i, s in enumerate(samples):
            row, column = divmod(i, columns)
            sx = leg_x + column * entry_width
            sy = leg_y + 6.5 + row * 5.5
            style = sample_summaries[i]["style"]
            # Swatch line
            builder.add_line(
                start=(sx + 3.0, sy + 2.0),
                end=(sx + 10.0, sy + 2.0),
                layer=layer_legend,
                outline_width_mm=0.4,
                outline_rgb=style["stroke_rgb"],
            )
            _add_marker(builder, sx + 6.5, sy + 2.0, style, layer_legend)
            txt = f"{s.sample_id}" + (f" ({s.rock_type})" if s.rock_type else "")
            builder.add_text(
                x=sx + 12.0,
                y=sy,
                width=entry_width - 14.0,
                height=4.0,
                text=txt,
                font_size_pt=6.5,
                layer=layer_legend,
            )


def build_ree_series_plan(
    samples: list[SampleGeochem],
    config: REESeriesConfig | None = None,
) -> GeologyBatchPlan:
    """Build a validated CorelDRAW batch operation plan for REE or spider normalized plots.

    Features:
    - Exact log10 vertical grid (e.g. 0.1, 1, 10, 100, 1000) with labels.
    - Element ticks and horizontal axis labels.
    - Discontinuous polyline curves per sample (skips missing/censored analytes without false interpolation).
    - Matching colors and symbols on valid measured points and legend entries.
    - Editable legend with sample IDs and rock types.
    - Complete numerical anomalies and audit metadata included in output.
    """
    cfg = config or REESeriesConfig()
    if not samples:
        raise ValueError("Cannot render REE series diagram without samples")
    if len({s.sample_id for s in samples})!=len(samples):raise ValueError('Sample IDs must be unique')

    ref = ReferenceModelRegistry.get(cfg.reference_model)
    elements = list(REE_ORDER) if cfg.diagram_type == "ree" else ref["element_order"]
    if any(element not in ref['composition'] for element in elements):
        raise ValueError('The selected reference lacks elements required for this diagram')

    # 1. Normalize all samples and compute anomalies
    matrix = _normalized_matrix(samples, ref)
    columns = {e: i for i, e in enumerate(ref["element_order"])}
    normalized = _records(matrix, ref["element_order"])
    anomalies = _records(_anomaly_matrix(_anomaly_columns(matrix, columns)), _ANOMALIES)
    plotted = matrix[:, [columns[e] for e in elements]]
    builder = GeologyPlanBuilder(layer_prefix=cfg.layer_prefix)
    layer_grid = builder.ensure_layer(f"{cfg.layer_prefix}_Grid")
    layer_axes = builder.ensure_layer(f"{cfg.layer_prefix}_Axes")
    layer_curves = builder.ensure_layer(f"{cfg.layer_prefix}_Curves")
    layer_text = builder.ensure_layer(f"{cfg.layer_prefix}_Text")
    layer_legend = builder.ensure_layer(f"{cfg.layer_prefix}_Legend")
    xs, ys, log_min, log_max = _draw_axes(
        builder, cfg, ref, elements, plotted, layer_axes, layer_grid, layer_text
    )
    sample_summaries, unplotted, warnings = _draw_samples(
        builder, cfg, layer_curves, elements, xs, ys, samples, normalized, anomalies
    )
    _draw_legend(builder, cfg, layer_legend, samples, sample_summaries)

    return builder.build(
        description=f"Normalized diagram: {cfg.title} using {cfg.reference_model}",
        metadata={
            "domain": "geochemistry",
            "diagram_type": cfg.diagram_type,
            "title": cfg.title,
            "reference_model": cfg.reference_model,
            "reference_source": ref["source"],
            "reference_unit": ref["unit"],
            "reference_sha256": ref["composition_sha256"],
            "normalization_convention": ref["convention"],
            "applicable_elements": elements,
            "unplotted_elements": list(unplotted),
            "warnings": warnings,
            "samples_count": len(samples),
            "samples": sample_summaries,
            "log_bounds": {"min": log_min, "max": log_max},
        },
    )


# Alias for spider / REE plan builder
build_ree_spider_plan = build_ree_series_plan
