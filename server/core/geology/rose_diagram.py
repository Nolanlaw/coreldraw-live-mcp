"""Geological rose diagram computation and CorelDRAW plan generation.

Supports:
- Directional azimuth data (0..360, unidirectional e.g. paleocurrents, striae)
- Axial azimuth data (0..180 bidirectional e.g. joint strikes, fault strikes)
- Standard circular statistics (Fisher 1993, Mardia & Jupp 2000)
- Fully editable CorelDRAW BATCH operations (petals, grid rings, radial spokes, labels)
"""
from __future__ import annotations

import math
from typing import Any
import numpy as np

from .models import AzimuthType, RoseDiagramConfig, GeologyBatchPlan
from .plan_builder import GeologyPlanBuilder


def calculate_circular_stats(azimuths,azimuth_type=AzimuthType.DIRECTIONAL):
    """NumPy circular resultant; axial observations use the double-angle method.

    A balanced sample has no defined mean direction. Keep that state explicit
    instead of reporting an arbitrary northward mean or a clipped finite SD.
    """
    kind=AzimuthType(azimuth_type)
    arr=np.asarray(azimuths,dtype=float)
    if arr.ndim!=1 or np.isinf(arr).any():raise ValueError('Use a one-dimensional finite azimuth series; NaN means missing')
    arr=arr[~np.isnan(arr)];n=len(arr);mult=2 if kind==AzimuthType.AXIAL else 1
    if not n:return {'count':0,'mean_azimuth_deg':None,'resultant_length_r':0.0,'circular_variance':1.0,'circular_std_deg':None}
    radians=np.deg2rad(arr*mult)
    c,s=float(np.mean(np.cos(radians))),float(np.mean(np.sin(radians)))
    r=min(1.0,math.hypot(c,s))
    defined=r>1e-12
    mean=(math.degrees(math.atan2(s,c))/mult)%(360/mult) if defined else None
    return {'count':n,'mean_azimuth_deg':mean,'resultant_length_r':r,'circular_variance':1-r,
            'circular_std_deg':math.degrees(math.sqrt(max(0,-2*math.log(r))))/mult if defined else None}


def bin_azimuth_data(
    azimuths: list[float] | np.ndarray,
    bin_width_deg: float = 10.0,
    azimuth_type: AzimuthType = AzimuthType.DIRECTIONAL,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, int]:
    """Bin azimuth measurements into angular sectors.

    Returns:
        bin_starts: Array of sector starting angles in degrees
        bin_ends: Array of sector ending angles in degrees
        counts: Frequency in each bin
        total_observations: Number of independent input observations (N)
    """
    arr = np.asarray(azimuths, dtype=float)
    if np.isinf(arr).any() or arr.ndim!=1:raise ValueError("Invalid azimuth data")
    arr = arr[~np.isnan(arr)]
    if not 0<bin_width_deg<=180 or not math.isclose(360/bin_width_deg,round(360/bin_width_deg)):
        raise ValueError("Bin width must divide360 degrees")
    n_total = len(arr)
    if n_total == 0:
        bin_starts = np.arange(0.0, 360.0, bin_width_deg)
        bin_ends = bin_starts + bin_width_deg
        return bin_starts, bin_ends, np.zeros_like(bin_starts), 0

    num_bins = int(round(360.0 / bin_width_deg))
    bin_edges = np.linspace(0.0, 360.0, num_bins + 1)
    bin_starts = bin_edges[:-1]
    bin_ends = bin_edges[1:]

    if azimuth_type == AzimuthType.AXIAL:
        # In structural geology, each axial measurement theta is mirrored to (theta + 180)
        # to form the full symmetric rose diagram. Total observations remains N.
        mod180 = arr % 180.0
        mirrored = (mod180 + 180.0) % 360.0
        all_angles = np.concatenate([mod180, mirrored])
        counts, _ = np.histogram(all_angles, bins=bin_edges)
    else:
        mod360 = arr % 360.0
        counts, _ = np.histogram(mod360, bins=bin_edges)

    return bin_starts, bin_ends, counts, n_total


def azimuth_to_page_xy(cx: float, cy: float, radius: float, azimuth_deg: float) -> tuple[float, float]:
    """Convert geological compass azimuth (0=North, 90=East) to CorelDRAW page top-left (x, y)."""
    rad = math.radians(azimuth_deg)
    x = cx + radius * math.sin(rad)
    y = cy - radius * math.cos(rad)
    return x, y


def build_rose_diagram_plan(
    azimuths: list[float] | np.ndarray,
    config: RoseDiagramConfig | None = None,
) -> GeologyBatchPlan:
    """Build a validated CorelDRAW operation plan for a geological rose diagram."""
    cfg = config or RoseDiagramConfig()
    builder = GeologyPlanBuilder(layer_prefix=cfg.layer_prefix)

    # Create separate layers for structural clarity
    layer_grid = builder.ensure_layer(f"{cfg.layer_prefix}_Grid")
    layer_petals = builder.ensure_layer(f"{cfg.layer_prefix}_Petals")
    layer_labels = builder.ensure_layer(f"{cfg.layer_prefix}_Labels")

    stats = calculate_circular_stats(azimuths, cfg.azimuth_type)
    bin_starts, bin_ends, counts, n_obs = bin_azimuth_data(azimuths, cfg.bin_width_deg, cfg.azimuth_type)

    max_count = int(np.max(counts)) if len(counts) > 0 and n_obs > 0 else 0
    max_pct = (max_count / n_obs * 100.0) if n_obs > 0 else 10.0
    # Round scale maximum nicely (e.g. to next 5% or 10%)
    scale_max_pct = max(5.0, math.ceil(max_pct / 5.0) * 5.0)

    cx = cfg.origin_x
    cy = cfg.origin_y
    r_max = cfg.radius_mm

    # 1. Concentric grid rings (percentages)
    ring_pcts = [scale_max_pct * (i + 1) / cfg.num_grid_rings for i in range(cfg.num_grid_rings)]
    for i, pct in enumerate(ring_pcts):
        ratio=pct / scale_max_pct
        r_ring = r_max * (math.sqrt(ratio) if cfg.proportional_to=='area' else ratio)
        builder.add_circle(
            cx=cx,
            cy=cy,
            radius=r_ring,
            name=f"rose_ring_{i+1}",
            layer=layer_grid,
            fill_rgb=None,
            outline_width_mm=0.15 if i < cfg.num_grid_rings - 1 else 0.35,
            outline_rgb=cfg.grid_color_rgb if i < cfg.num_grid_rings - 1 else (100, 100, 100),
        )
        # Tick label along North axis (offset slightly to right)
        builder.add_text(
            x=cx + 1.0,
            y=cy - r_ring - 2.0,
            width=12.0,
            height=4.0,
            text=f"{pct:.0f}%",
            font_size_pt=6.5,
            name=f"rose_ring_lbl_{i+1}",
            layer=layer_grid,
        )

    # 2. Radial spokes (every 30 degrees)
    for deg in range(0, 360, 30):
        x_end, y_end = azimuth_to_page_xy(cx, cy, r_max, float(deg))
        builder.add_line(
            start=(cx, cy),
            end=(x_end, y_end),
            name=f"rose_spoke_{deg:03d}",
            layer=layer_grid,
            outline_width_mm=0.15,
            outline_rgb=cfg.grid_color_rgb,
        )

    # 3. Cardinal direction labels (N, E, S, W)
    cardinals = [
        (0.0, "N", cx - 2.5, cy - r_max - 8.0),
        (90.0, "E", cx + r_max + 3.0, cy - 2.5),
        (180.0, "S", cx - 2.5, cy + r_max + 3.0),
        (270.0, "W", cx - r_max - 8.0, cy - 2.5),
    ]
    for _, text, lx, ly in cardinals:
        builder.add_text(
            x=lx,
            y=ly,
            width=6.0,
            height=5.0,
            text=text,
            font_size_pt=10.0,
            bold=True,
            name=f"rose_card_{text}",
            layer=layer_labels,
        )

    # 4. Sector petals
    if n_obs > 0 and max_count > 0:
        for i in range(len(bin_starts)):
            cnt = counts[i]
            if cnt == 0:
                continue
            pct = cnt / n_obs * 100.0
            if cfg.proportional_to == "area":
                r_petal = r_max * math.sqrt(pct / scale_max_pct)
            else:
                r_petal = r_max * (pct / scale_max_pct)

            a1 = float(bin_starts[i])
            a2 = float(bin_ends[i])

            # Build wedge polygon: center -> arc(a1..a2) -> center
            # Sample arc every 2 degrees for smooth rendering
            num_arc_pts = max(3, int(math.ceil((a2 - a1) / 2.0)) + 1)
            arc_angles = np.linspace(a1, a2, num_arc_pts)

            pts: list[tuple[float, float]] = [(cx, cy)]
            for ang in arc_angles:
                pts.append(azimuth_to_page_xy(cx, cy, r_petal, float(ang)))
            pts.append((cx, cy))

            builder.add_polyline(
                points=pts,
                closed=True,
                name=f"rose_petal_{int(a1):03d}",
                layer=layer_petals,
                fill_rgb=cfg.petal_fill_rgb,
                outline_width_mm=0.25,
                outline_rgb=cfg.petal_outline_rgb,
            )

    # 5. Title & statistical summary
    builder.add_text(
        x=cx - r_max,
        y=cy - r_max - 18.0,
        width=r_max * 2.0,
        height=6.0,
        text=cfg.title,
        font_size_pt=12.0,
        bold=True,
        name="rose_title",
        layer=layer_labels,
    )
    mean=stats['mean_azimuth_deg']
    summary_text = (f"N = {stats['count']} | Mean = " +
        (f"{mean:.1f}°" if mean is not None else 'undefined') +
        f" | R = {stats['resultant_length_r']:.3f} | Type = {cfg.azimuth_type.value}")
    builder.add_text(
        x=cx - r_max,
        y=cy + r_max + 14.0,
        width=r_max * 2.0,
        height=5.0,
        text=summary_text,
        font_size_pt=8.0,
        name="rose_summary",
        layer=layer_labels,
    )

    metadata = {
        "type": "rose_diagram",
        "azimuth_type": cfg.azimuth_type.value,
        "statistics": stats,
        "bin_width_deg": cfg.bin_width_deg,
        "scale_max_percent": scale_max_pct,
        "observation_count": n_obs,
        "petal_scaling": cfg.proportional_to,
    }
    return builder.build(description=f"Rose Diagram: {cfg.title}", metadata=metadata)
