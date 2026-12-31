"""Label placement, leaders and plan completion."""
from __future__ import annotations

from .column_beds import _draw_bed
from .column_headers import _draw_headers
from .column_scale import _place_beds
from .models import GeologyBatchPlan, StratigraphicColumnConfig, StratigraphicUnit
from .plan_builder import GeologyPlanBuilder
from dataclasses import asdict


def _draw_units(builder, cfg, units, layout, layer_grid, layer_log, layer_text):
    note_positions = iter(layout.note_positions)
    callouts = layout.callouts
    x_end, label_width = layout.lanes.x_end, layout.lanes.label_width
    beds = zip(units, layout.heights.tolist(), layout.y_tops.tolist(), layout.y_bottoms.tolist(),
               layout.strokes.tolist(), layout.colors)
    for idx, bed in enumerate(beds):
        unit, unit_h, unit_y_top = bed[:3]
        edge = _draw_bed(builder, cfg, layout.lanes, idx, *bed, layer_grid, layer_log, layer_text)
        # Keep the horizontal part inside this bed. Only fan the leaders out
        # in the free gutter, preserving depth order and space for later notes.
        if unit.unit_id in callouts:
            note = callouts[unit.unit_id]
            mid_y = unit_y_top + unit_h / 2
            label_h = note["height_mm"]
            label_y, _ = next(note_positions)
            note["midpoint_y"] = mid_y
            note["leader_name"] = builder.add_polyline(
                [(edge, mid_y), (x_end, mid_y), (x_end + 6, label_y + label_h / 2)],
                layer=layer_text, name=f"leader_{note['number']:04d}_{unit.unit_id}",
                outline_width_mm=min(.15, unit_h / 2), outline_rgb=(50, 65, 75),
            )
            note["label_name"] = builder.add_text(
                x_end + 7, label_y, label_width, label_h, note["text"], font_size_pt=6.5,
                layer=layer_text, name=f"callout_{note['number']:04d}_{unit.unit_id}", is_artistic=False,
            )


def _draw_legend(builder, cfg, layout, layer_legend):
    # 4. Wrap layout.swatches below both the log and any stacked callouts.
    if cfg.show_legend:
        legend_x = layout.lanes.x_ruler
        legend_y = layout.y_top_base + layout.body_height + 5.0
        legend_w = layout.lanes.total_width_mm
        entry_width = legend_w / layout.legend_columns
        # Legend box
        builder.add_rectangle(
            x=legend_x,
            y=legend_y,
            width=legend_w,
            height=layout.legend_h,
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

        for i, (lith_name, rgb) in enumerate(layout.swatches):
            row, column = divmod(i, layout.legend_columns)
            entry_x = legend_x + column * entry_width
            swatch_y = legend_y + 7.0 + row * 6.0
            builder.add_rectangle(
                x=entry_x + 3.0,
                y=swatch_y,
                width=6.0,
                height=4.5,
                layer=layer_legend,
                fill_rgb=rgb,
                outline_width_mm=0.2,
                outline_rgb=(60, 60, 60),
            )
            builder.add_text(
                x=entry_x + 11.0,
                y=swatch_y + 0.5,
                width=entry_width - 13.0,
                height=4.0,
                text=lith_name,
                font_size_pt=6.5,
                layer=layer_legend,
            )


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

    layout = _place_beds(cfg, units)
    _draw_headers(builder, cfg, units, layout, layer_grid, layer_text)
    _draw_units(builder, cfg, units, layout, layer_grid, layer_log, layer_text)
    _draw_legend(builder, cfg, layout, layer_legend)
    min_depth, max_depth = units[0].top_depth, units[-1].bottom_depth
    return builder.build(
        description=f"Stratigraphic column: {cfg.title} ({min_depth} to {max_depth} {cfg.depth_unit})",
        metadata={
            "domain": "stratigraphy",
            "units_count": len(units),
            "min_depth": min_depth,
            "max_depth": max_depth,
            "depth_unit": cfg.depth_unit,
            "scale_mm_per_unit": cfg.scale_mm_per_unit,
            "page_width_mm": cfg.page_width_mm,
            "page_height_mm": cfg.page_height_mm,
            "margin_mm": cfg.margin_mm,
            "callouts": list(layout.callouts.values()),
            "legend_entries": [{"lithology": name, "fill_color_rgb": rgb} for name, rgb in layout.swatches]
                              if cfg.show_legend else [],
            "warnings": layout.warnings,
            "units": [asdict(unit) for unit in units],
        },
    )
