"""Geological rose diagram computation and CorelDRAW plan generation.

Supports:
- Directional azimuth data (0..360, unidirectional e.g. paleocurrents, striae)
- Axial azimuth data (0..180 bidirectional e.g. joint strikes, fault strikes)
- Standard circular statistics (Fisher 1993, Mardia & Jupp 2000)
- Fully editable CorelDRAW BATCH operations (petals, grid rings, radial spokes, labels)
"""
from __future__ import annotations

import math
from dataclasses import replace

import numpy as np

from .models import AzimuthType, RoseDiagramConfig, GeologyBatchPlan, rose_bin_count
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
    period = 360.0 / mult
    radians = np.deg2rad((arr % period) * mult)
    c,s=float(np.mean(np.cos(radians))),float(np.mean(np.sin(radians)))
    r=min(1.0,math.hypot(c,s))
    defined=r>1e-12
    mean = None
    if defined:
        mean = (math.degrees(math.atan2(s, c)) / mult) % period
        if min(mean, period - mean) <= 1e-12:
            mean = 0.0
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
    num_bins = rose_bin_count(bin_width_deg, azimuth_type)
    arr = np.asarray(azimuths, dtype=float)
    if np.isinf(arr).any() or arr.ndim!=1:raise ValueError("Invalid azimuth data")
    arr = arr[~np.isnan(arr)]
    n_total = len(arr)
    # Divide last so that decimal edges such as 0.3 are rounded only once.
    bin_edges = np.arange(num_bins + 1) * 360.0 / num_bins
    bin_starts = bin_edges[:-1]
    bin_ends = bin_edges[1:]

    axial = azimuth_type == AzimuthType.AXIAL
    period = 180.0 if axial else 360.0
    angles = arr % period
    # 180.7 % 180 rounds below 0.7. Restore an edge only if it reproduces
    # the original measurement, preserving values immediately below it.
    nearest = bin_edges[np.rint(angles * num_bins / 360.0).astype(int)]
    on_edge = (np.abs(angles - nearest) <= 1e-12) & ((arr - angles) + nearest == arr)
    angles[on_edge] = nearest[on_edge]
    edges = bin_edges[:num_bins // 2 + 1] if axial else bin_edges
    counts, _ = np.histogram(angles, bins=edges)
    if axial:
        # Mirror already binned observations. Their independent count stays N.
        counts = np.tile(counts, 2)

    return bin_starts, bin_ends, counts, n_total


bin_azimuths = compute_rose_bins = bin_azimuth_data


def azimuth_to_page_xy(cx: float, cy: float, radius: float, azimuth_deg: float) -> tuple[float, float]:
    """Convert geological compass azimuth (0=North, 90=East) to CorelDRAW page top-left (x, y)."""
    rad = math.radians(azimuth_deg)
    x = cx + radius * math.sin(rad)
    y = cy - radius * math.cos(rad)
    return x, y


def azimuths_to_page_xy_batch(cx, cy, radii, azimuths_deg) -> tuple[np.ndarray, np.ndarray]:
    """Broadcast radii and clockwise azimuths into page X and Y coordinates."""
    angles = np.deg2rad(np.asarray(azimuths_deg, dtype=float))
    radii = np.asarray(radii, dtype=float)
    return cx + radii * np.sin(angles), cy - radii * np.cos(angles)


def _draw_grid(builder, cfg, layer_grid, layer_labels, scale_max_pct, scaled_radius):
    cx = cfg.origin_x
    cy = cfg.origin_y
    r_max = cfg.radius_mm
    # 1. Concentric grid rings (percentages)
    ring_pcts = [scale_max_pct * (i + 1) / cfg.num_grid_rings for i in range(cfg.num_grid_rings)]
    for i, pct in enumerate(ring_pcts):
        builder.add_circle(
            cx=cx,
            cy=cy,
            radius=scaled_radius(pct),
            name=f"rose_ring_{i+1}",
            layer=layer_grid,
            fill_rgb=None,
            outline_width_mm=0.15 if i < cfg.num_grid_rings - 1 else 0.35,
            outline_rgb=cfg.grid_color_rgb if i < cfg.num_grid_rings - 1 else (100, 100, 100),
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

    return ring_pcts


def _draw_summary(builder, cfg, layer_labels, stats, scaling_caption):
    cx = cfg.origin_x
    cy = cfg.origin_y
    r_max = cfg.radius_mm
    # 6. Title & statistical summary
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
    mean = stats["mean_azimuth_deg"]
    if mean is not None:
        mean = round(mean, 1) % (180 if cfg.azimuth_type == AzimuthType.AXIAL else 360)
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
    builder.add_text(
        x=cx - r_max, y=cy + r_max + 20.0, width=r_max * 2, height=5.0,
        text=scaling_caption, font_size_pt=8.0, name="rose_scaling", layer=layer_labels,
    )


def build_rose_diagram_plan(
    azimuths: list[float] | np.ndarray,
    config: RoseDiagramConfig | None = None,
) -> GeologyBatchPlan:
    """Build a validated CorelDRAW operation plan for a geological rose diagram."""
    # Config dataclasses are mutable. Validate a snapshot before allocating arrays.
    cfg = replace(config) if config is not None else RoseDiagramConfig()
    builder = GeologyPlanBuilder(layer_prefix=cfg.layer_prefix)

    # Create separate layers for structural clarity
    layer_grid = builder.ensure_layer(f"{cfg.layer_prefix}_Grid")
    layer_petals = builder.ensure_layer(f"{cfg.layer_prefix}_Petals")
    layer_labels = builder.ensure_layer(f"{cfg.layer_prefix}_Labels")

    observations = np.asarray(azimuths, dtype=float)
    bin_starts, bin_ends, counts, n_obs = bin_azimuth_data(observations, cfg.bin_width_deg, cfg.azimuth_type)
    stats = calculate_circular_stats(observations, cfg.azimuth_type)
    scaling_caption = ("Scaling: Area-proportional (r ∝ √f)" if cfg.proportional_to == "area"
                       else "Scaling: Frequency-proportional (r ∝ f)")

    max_count = int(np.max(counts))
    # Round up to a 5% step using counts so exact multiples stay on the ring.
    scale_max_pct = 5.0 * math.ceil(20 * max_count / n_obs) if n_obs else 10.0

    cx = cfg.origin_x
    cy = cfg.origin_y
    r_max = cfg.radius_mm

    def scaled_radius(pct):
        ratio = pct / scale_max_pct
        return r_max * (math.sqrt(ratio) if cfg.proportional_to == "area" else ratio)

    ring_pcts = _draw_grid(builder, cfg, layer_grid, layer_labels, scale_max_pct, scaled_radius)
    # 4. Sector petals
    bins = [
        {"bin_index": i, "start_deg": float(start), "end_deg": float(end), "count": int(count)}
        for i, (start, end, count) in enumerate(zip(bin_starts, bin_ends, counts))
    ]
    if n_obs > 0 and max_count > 0:
        indices = np.flatnonzero(counts)
        ratios = (100.0 * counts[indices] / n_obs) / scale_max_pct
        radii = r_max * (np.sqrt(ratios) if cfg.proportional_to == "area" else ratios)
        # Uniform sectors have the same number of two-degree arc intervals.
        # Derive it from the validated bin count (integer degrees divide 360 exactly).
        num_arc_pts = max(3, math.ceil(180 / len(counts)) + 1)
        angles = np.linspace(bin_starts[indices], bin_ends[indices], num_arc_pts, axis=1)
        xs, ys = azimuths_to_page_xy_batch(cx, cy, radii[:, None], angles)
        arcs = np.stack((xs, ys), axis=-1).tolist()
        for i, arc in zip(indices.tolist(), arcs):
            bins[i]["name"] = builder.add_polyline(
                points=[(cx, cy), *arc],
                closed=True,
                name=f"{cfg.layer_prefix}_rose_petal_{i:04d}",
                layer=layer_petals,
                fill_rgb=cfg.petal_fill_rgb,
                outline_width_mm=0.25,
                outline_rgb=cfg.petal_outline_rgb,
            )

    # 5. Keep ring labels visible even when a filled petal spans north.
    for i, pct in enumerate(ring_pcts):
        builder.add_text(
            x=cx + 1.0, y=cy - scaled_radius(pct) - 2.0, width=12.0, height=4.0,
            text=f"{pct:.2f}".rstrip("0").rstrip(".") + "%", font_size_pt=6.5,
            name=f"rose_ring_lbl_{i+1}", layer=layer_labels,
        )

    _draw_summary(builder, cfg, layer_labels, stats, scaling_caption)

    metadata = {
        "type": "rose_diagram",
        "azimuth_type": cfg.azimuth_type.value,
        "statistics": stats,
        "bin_width_deg": cfg.bin_width_deg,
        "bins": bins,
        "scale_max_percent": scale_max_pct,
        "observation_count": n_obs,
        "petal_scaling": cfg.proportional_to,
        "scaling_caption": scaling_caption,
    }
    return builder.build(description=f"Rose Diagram: {cfg.title}", metadata=metadata)
