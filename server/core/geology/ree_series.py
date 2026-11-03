"""Geochemical REE and multi-element spider normalized series computation and CorelDRAW plan generation.

Complies with strict geochemical reporting and transformation standards:
- Preserves sample IDs, analyte units, and missing/censored states (e.g. '<0.01').
- Never silently converts censored or non-positive values to false log points.
- Standard reference models:
  * Chondrite_MS95 (McDonough & Sun 1995 CI chondrite)
  * PM_SM89 (Sun & McDonough 1989 primitive mantle spider)
- Exact anomaly calculations:
  * Eu/Eu* = Eu_N / sqrt(Sm_N * Gd_N)
  * Ce/Ce* = Ce_N / sqrt(La_N * Pr_N)
  * (La/Yb)_N = La_N / Yb_N
- Discontinuous polyline segmentation across missing/censored analytes.
- Validated CorelDRAW BATCH operations (log grid, axes, polylines, markers, legend).
"""
from __future__ import annotations

import math
from copy import deepcopy
from typing import Any

from .models import AnalyteValue, SampleGeochem, REESeriesConfig, GeologyBatchPlan
from .plan_builder import GeologyPlanBuilder


# ---------------------------------------------------------------------------
# Primary Reference Compositions (ppm)
# ---------------------------------------------------------------------------

# Reference numbers are exported from the installed, versioned pyrolite database.
# Keep the published model IDs distinct; primitive mantle is not CI chondrite.
import json
from pathlib import Path
_REFERENCE_DATA = json.loads(Path(__file__).with_name('reference_compositions.json').read_text(encoding='utf8'))
REE_ORDER = ['La','Ce','Pr','Nd','Sm','Eu','Gd','Tb','Dy','Ho','Er','Tm','Yb','Lu']
SPIDER_ORDER = ['Cs','Rb','Ba','Th','U','Nb','Ta','K','La','Ce','Pb','Pr','Sr','Nd','P','Sm','Zr','Hf','Eu','Ti','Gd','Tb','Dy','Y','Ho','Er','Tm','Yb','Lu']
CHONDRITE_MS95_REE = {e:_REFERENCE_DATA['references']['Chondrite_MS95']['composition'][e] for e in REE_ORDER}
PM_SM89_SPIDER = {e:_REFERENCE_DATA['references']['PM_SM89']['composition'][e] for e in SPIDER_ORDER}
CHONDRITE_MS95 = CHONDRITE_MS95_REE
PM_SM89 = PM_SM89_SPIDER


class ReferenceModelRegistry:
    """Registry and adapter for geochemical normalization models."""
    _registry: dict[str, dict[str, Any]] = {
        "Chondrite_MS95": {
            "source": "McDonough & Sun (1995)",
            "description": "CI Chondrite REE normalization",
            "unit": "ppm",
            "composition": CHONDRITE_MS95_REE,
            "element_order": list(CHONDRITE_MS95_REE.keys()),
        },
        "PM_SM89": {
            "source": "Sun & McDonough (1989)",
            "description": "Primitive Mantle trace elements",
            "unit": "ppm",
            "composition": PM_SM89_SPIDER,
            "element_order": list(PM_SM89_SPIDER.keys()),
        },
    }

    @classmethod
    def get(cls, name: str) -> dict[str, Any]:
        if name not in cls._registry:
            available = ", ".join(cls._registry.keys())
            raise KeyError(f"Unknown reference model '{name}'. Available models: {available}")
        return deepcopy(cls._registry[name])

    @classmethod
    def register_custom(
        cls,
        name: str,
        composition: dict[str, float],
        source: str = "Custom / Main adapter",
        unit: str = "ppm",
        element_order: list[str] | None = None,
    ) -> None:
        """Register a separately named, explicitly sourced custom reference."""
        if not name.strip() or name in cls._registry:
            raise ValueError('Choose a new reference name; existing models are immutable')
        if not source.strip() or not composition or any(not math.isfinite(v) or v<=0 for v in composition.values()):
            raise ValueError('A reference needs a source and positive finite concentrations')
        unit_conversion_factor(unit,'ppm')
        if element_order is not None and (len(set(element_order))!=len(element_order) or set(element_order)!=set(composition)):
            raise ValueError('Element order must contain each reference element exactly once')
        cls._registry[name] = {
            "source": source,
            "description": f"Custom reference model: {name}",
            "unit": unit,
            "composition": dict(composition),
            "element_order": element_order or list(composition.keys()),
        }


# ---------------------------------------------------------------------------
# Normalization & Anomaly Computations
# ---------------------------------------------------------------------------

def unit_conversion_factor(sample_unit: str, target_unit: str = "ppm") -> float:
    """Return multiplier to convert sample unit to reference unit (default ppm)."""
    factors={'ppm':1.0,'ppb':0.001,'wt%':10000.0,'%':10000.0,'wt_percent':10000.0}
    s,t=sample_unit.strip().lower(),target_unit.strip().lower()
    if s not in factors or t not in factors:
        raise ValueError(f"Unsupported unit conversion from '{sample_unit}' to '{target_unit}'")
    return factors[s]/factors[t]


def normalize_sample(
    sample: SampleGeochem,
    reference_model_name: str = "Chondrite_MS95",
) -> dict[str, float | None]:
    """Normalize sample analytes against a reference model.

    Preserves missing and censored analytes as None; strictly avoids fake log values.
    """
    ref = ReferenceModelRegistry.get(reference_model_name)
    ref_comp: dict[str, float] = ref["composition"]
    target_unit: str = ref["unit"]

    normalized: dict[str, float | None] = {}
    for elem, ref_val in ref_comp.items():
        if elem not in sample.analytes:
            normalized[elem] = None
            continue
        analyte = sample.analytes[elem]
        if not analyte.is_valid_positive():
            # Preserved as None to prevent invalid logarithmic distortion
            normalized[elem] = None
        else:
            factor = unit_conversion_factor(analyte.unit or sample.unit, target_unit)
            sample_val_in_ref_unit = analyte.value * factor
            normalized[elem] = sample_val_in_ref_unit / ref_val

    return normalized


def calculate_geochem_anomalies(
    normalized: dict[str, float | None],
) -> dict[str, float | None]:
    """Compute standard REE anomalies and fractionation ratios.

    Formulas:
    - Eu/Eu* = Eu_N / sqrt(Sm_N * Gd_N)
    - Ce/Ce* = Ce_N / sqrt(La_N * Pr_N)
    - (La/Yb)_N = La_N / Yb_N

    Returns None if required normalized elements are missing or nonpositive.
    """
    out: dict[str, float | None] = {
        "eu_anomaly": None,
        "ce_anomaly": None,
        "la_yb_n": None,
    }

    # Eu/Eu*
    eu = normalized.get("Eu")
    sm = normalized.get("Sm")
    gd = normalized.get("Gd")
    if eu is not None and sm is not None and gd is not None:
        if eu > 0 and sm > 0 and gd > 0:
            out["eu_anomaly"] = float(eu / math.sqrt(sm * gd))

    # Ce/Ce*
    ce = normalized.get("Ce")
    la = normalized.get("La")
    pr = normalized.get("Pr")
    if ce is not None and la is not None and pr is not None:
        if ce > 0 and la > 0 and pr > 0:
            out["ce_anomaly"] = float(ce / math.sqrt(la * pr))

    # (La/Yb)_N
    yb = normalized.get("Yb")
    if la is not None and yb is not None:
        if la > 0 and yb > 0:
            out["la_yb_n"] = float(la / yb)

    return out


# Convenient aliases
calculate_anomalies = calculate_geochem_anomalies

def normalize_geochem_series(
    samples: list[SampleGeochem],
    reference_model_name: str = "Chondrite_MS95",
) -> list[dict[str, float | None]]:
    """Normalize a series of samples against the reference model."""
    return [normalize_sample(s, reference_model_name) for s in samples]


# ---------------------------------------------------------------------------
# CorelDRAW Batch Plan Generation
# ---------------------------------------------------------------------------

def build_ree_series_plan(
    samples: list[SampleGeochem],
    config: REESeriesConfig | None = None,
) -> GeologyBatchPlan:
    """Build a validated CorelDRAW batch operation plan for REE or spider normalized plots.

    Features:
    - Exact log10 vertical grid (e.g. 0.1, 1, 10, 100, 1000) with labels.
    - Element ticks and horizontal axis labels.
    - Discontinuous polyline curves per sample (skips missing/censored analytes without false interpolation).
    - Sample marker circles on valid measured points.
    - Editable legend with sample IDs and rock types.
    - Complete numerical anomalies and audit metadata included in output.
    """
    cfg = config or REESeriesConfig()
    if not samples:
        raise ValueError("Cannot render REE series diagram without samples")
    if len({s.sample_id for s in samples})!=len(samples):raise ValueError('Sample IDs must be unique')

    ref = ReferenceModelRegistry.get(cfg.reference_model)
    elements: list[str] = REE_ORDER if cfg.diagram_type=='ree' else ref["element_order"]
    if any(element not in ref['composition'] for element in elements):
        raise ValueError('The selected reference lacks elements required for this diagram')

    # 1. Normalize all samples and compute anomalies
    normalized_data: list[tuple[SampleGeochem, dict[str, float | None], dict[str, float | None]]] = []
    all_valid_norm_values: list[float] = []

    for s in samples:
        norm = normalize_sample(s, cfg.reference_model)
        anom = calculate_geochem_anomalies(norm)
        normalized_data.append((s, norm, anom))
        for v in (norm[element] for element in elements):
            if v is not None and v > 0:
                all_valid_norm_values.append(v)

    # Determine Y-axis logarithmic range
    if all_valid_norm_values:
        data_min = min(all_valid_norm_values)
        data_max = max(all_valid_norm_values)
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
    if any(not log_min <= math.log10(value) <= log_max for value in all_valid_norm_values):
        raise ValueError('Requested logarithmic limits exclude measured values; expand the limits')
    log_range = log_max - log_min
    if log_range <= 0:
        log_max = log_min + 2.0
        log_range = 2.0

    builder = GeologyPlanBuilder(layer_prefix=cfg.layer_prefix)
    layer_grid = builder.ensure_layer(f"{cfg.layer_prefix}_Grid")
    layer_axes = builder.ensure_layer(f"{cfg.layer_prefix}_Axes")
    layer_curves = builder.ensure_layer(f"{cfg.layer_prefix}_Curves")
    layer_text = builder.ensure_layer(f"{cfg.layer_prefix}_Text")
    layer_legend = builder.ensure_layer(f"{cfg.layer_prefix}_Legend")

    # Title
    builder.add_text(
        x=cfg.origin_x,
        y=cfg.origin_y - 12.0,
        width=cfg.plot_width_mm,
        height=7.0,
        text=f"{cfg.title} ({cfg.reference_model})",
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
    y_axis_label = f"Sample / {ref['source']}"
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

    # 3. Element Columns (X-coordinates)
    num_elements = len(elements)
    dx = cfg.plot_width_mm / max(num_elements - 1, 1) if num_elements > 1 else cfg.plot_width_mm
    elem_x_coords: dict[str, float] = {}
    tick_font_pt = 6.0 if num_elements > 20 else 7.5

    for i, elem in enumerate(elements):
        ex = cfg.origin_x + i * dx
        elem_x_coords[elem] = ex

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

    # 4. Sample Curves and Markers
    sample_summaries = []
    for idx, (sample, norm, anom) in enumerate(normalized_data):
        stroke = sample.stroke_rgb
        marker_c = sample.marker_rgb

        # Partition valid points into contiguous segments (handling missing/censored gaps)
        segments: list[list[tuple[float, float]]] = []
        current_segment: list[tuple[float, float]] = []
        valid_points: list[tuple[float, float]] = []

        for elem in elements:
            val = norm.get(elem)
            if val is not None and val > 0:
                pt = (elem_x_coords[elem], norm_to_y(val))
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
                    outline_rgb=stroke,
                    name=f"{cfg.layer_prefix}_{sample.sample_id}_seg{s_idx+1}",
                )

        # Render marker circles at each valid data point
        for p_idx, (px, py) in enumerate(valid_points):
            builder.add_circle(
                cx=px,
                cy=py,
                radius=0.75,
                layer=layer_curves,
                fill_rgb=marker_c,
                outline_width_mm=0.15,
                outline_rgb=(20, 20, 20),
            )

        sample_summaries.append({
            "sample_id": sample.sample_id,
            "unit": sample.unit,
            "rock_type": sample.rock_type,
            "anomalies": anom,
            "valid_elements": len(valid_points),
            "total_elements": len(elements),
            "normalized": norm,
            "assays": {e:{'value':a.value,'censored':a.censored,'detection_limit':a.detection_limit,
                'raw':a.raw_str,'unit':a.unit or sample.unit} for e,a in sample.analytes.items()},
        })

    # 5. Legend
    if cfg.show_legend:
        leg_x = cfg.origin_x + cfg.plot_width_mm + 6.0
        leg_y = cfg.origin_y
        leg_w = 48.0
        leg_h = 8.0 + len(samples) * 5.5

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
            sy = leg_y + 6.5 + i * 5.5
            # Swatch line
            builder.add_line(
                start=(leg_x + 3.0, sy + 2.0),
                end=(leg_x + 10.0, sy + 2.0),
                layer=layer_legend,
                outline_width_mm=0.4,
                outline_rgb=s.stroke_rgb,
            )
            builder.add_circle(
                cx=leg_x + 6.5,
                cy=sy + 2.0,
                radius=0.75,
                layer=layer_legend,
                fill_rgb=s.marker_rgb,
                outline_width_mm=0.15,
                outline_rgb=(0, 0, 0),
            )
            txt = f"{s.sample_id}" + (f" ({s.rock_type})" if s.rock_type else "")
            builder.add_text(
                x=leg_x + 12.0,
                y=sy,
                width=leg_w - 14.0,
                height=4.0,
                text=txt,
                font_size_pt=6.5,
                layer=layer_legend,
            )

    return builder.build(
        description=f"Normalized diagram: {cfg.title} using {cfg.reference_model}",
        metadata={
            "domain": "geochemistry",
            "reference_model": cfg.reference_model,
            "reference_source": ref["source"],
            "samples_count": len(samples),
            "samples": sample_summaries,
            "log_bounds": {"min": log_min, "max": log_max},
        },
    )


# Alias for spider / REE plan builder
build_ree_spider_plan = build_ree_series_plan
