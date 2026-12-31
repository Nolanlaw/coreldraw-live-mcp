"""Editable stereonets using the locally hardened MIT mplstereonet numerical kernel.

The final projection adapts the upstream Lambert/Stereographic transform into
page millimetres. North is up, azimuth clockwise, and the lower hemisphere is
explicit. See core/vendor/provenance.json and the retained upstream license.
"""
from __future__ import annotations
import math
import numpy as np
from core.vendor import mplstereonet_math as sm
from .models import StructuralFeature,StereonetConfig,GeologyBatchPlan
from .plan_builder import GeologyPlanBuilder
from .stereo_plot import _draw_frame, _draw_features, _draw_legend


def _orientation(strike,dip):
    if not math.isfinite(strike) or not math.isfinite(dip) or not 0<=dip<=90:
        raise ValueError('RHR strike must be finite and dip must be0..90 degrees')


def plane_to_pole(strike_deg,dip_deg):
    _orientation(strike_deg,dip_deg)
    plunge,bearing=sm.pole2plunge_bearing(float(strike_deg)%360,float(dip_deg))
    return float(bearing[0]),float(plunge[0])


def dip_direction_to_strike(dip_dir_deg):
    if not math.isfinite(dip_dir_deg):raise ValueError('Dip direction must be finite')
    return (dip_dir_deg-90)%360


def _project(lon,lat,radius,projection):
    # Adapted from upstream stereonet_transforms.py transform_non_affine.
    # The primitive hemisphere has radius sqrt(2) in Lambert coordinates and
    # radius2 in stereographic coordinates; scale it to the requested mm.
    lon,lat=np.asarray(lon),np.asarray(lat)
    cos_c=np.cos(lat)*np.cos(lon)
    denominator=(np.sqrt(1+cos_c) if projection=='equal_area' else 1+cos_c)
    if projection not in ('equal_area','equal_angle'):raise ValueError('Unknown stereonet projection')
    return radius*np.cos(lat)*np.sin(lon)/denominator,-radius*np.sin(lat)/denominator


def project_line_to_stereonet(trend_deg,plunge_deg,radius_mm,projection='equal_area'):
    if (not math.isfinite(trend_deg) or not 0 <= plunge_deg <= 90
            or not math.isfinite(radius_mm) or radius_mm <= 0):
        raise ValueError('Lower-hemisphere trend/plunge and positive radius are required')
    # Direct half-angle formula stays accurate near both the rim and the centre.
    half_angle = math.radians(90 - plunge_deg) / 2
    if projection == "equal_area":
        radius = radius_mm * (math.sqrt(2) * math.sin(half_angle))
    elif projection == "equal_angle":
        radius = radius_mm * math.tan(half_angle)
    else:
        raise ValueError("Unknown stereonet projection")
    trend = math.radians(trend_deg % 360)
    return radius * math.sin(trend), -radius * math.cos(trend)


def project_lower_hemisphere_equal_area(trend_deg,plunge_deg,radius_mm):
    return project_line_to_stereonet(trend_deg,plunge_deg,radius_mm,'equal_area')


def project_lower_hemisphere_equal_angle(trend_deg,plunge_deg,radius_mm):
    return project_line_to_stereonet(trend_deg,plunge_deg,radius_mm,'equal_angle')


def generate_great_circle_points(strike_deg,dip_deg,radius_mm,projection='equal_area',num_points=73):
    _orientation(strike_deg,dip_deg)
    if not math.isfinite(radius_mm) or radius_mm <= 0 or projection not in ("equal_area", "equal_angle"):
        raise ValueError("Select a known projection and positive finite radius")
    if num_points<3:raise ValueError('Great circle needs at least3 vertices')
    if dip_deg==0:
        angles = np.linspace(0, 2 * np.pi, num_points - 1, endpoint=False)
        ring = [(radius_mm * math.sin(a), -radius_mm * math.cos(a)) for a in angles]
        return [*ring, ring[0]]
    x,y=_project(*sm.plane(float(strike_deg)%360,float(dip_deg),segments=num_points),radius_mm,projection)
    return [(float(a),float(b)) for a,b in zip(x[:,0],y[:,0])]


great_circle_path=generate_great_circle_points


def _angles_batch(azimuths, inclinations):
    a, b = np.broadcast_arrays(np.atleast_1d(np.asarray(azimuths, dtype=float)),
                               np.atleast_1d(np.asarray(inclinations, dtype=float)))
    if a.ndim != 1 or not np.isfinite(a).all() or not ((b >= 0) & (b <= 90)).all():
        raise ValueError("Use finite one-dimensional azimuths and inclinations in 0..90 degrees")
    return a % 360.0, b


def _check_projection(radius, projection):
    if not math.isfinite(radius) or radius <= 0 or projection not in ("equal_area", "equal_angle"):
        raise ValueError("Select a known projection and positive finite radius")


def project_lines_batch(trends_deg, plunges_deg, radius_mm, projection="equal_area") -> tuple[np.ndarray, np.ndarray]:
    """Page offsets for lower-hemisphere lines, broadcasting scalar angles."""
    _check_projection(radius_mm, projection)
    trends, plunges = _angles_batch(trends_deg, plunges_deg)
    half_angle = np.deg2rad(90.0 - plunges) / 2
    radial = math.sqrt(2) * np.sin(half_angle) if projection == "equal_area" else np.tan(half_angle)
    radius = radius_mm * radial
    trend = np.deg2rad(trends)
    return radius * np.sin(trend), -radius * np.cos(trend)


def planes_to_poles_batch(strikes_deg, dips_deg) -> tuple[np.ndarray, np.ndarray]:
    """Return (trend, plunge) for right-hand-rule planes."""
    strikes, dips = _angles_batch(strikes_deg, dips_deg)
    plunge, bearing = sm.pole2plunge_bearing(strikes, dips)
    return bearing, plunge


def generate_great_circles_batch(strikes_deg, dips_deg, radius_mm, projection="equal_area",
                                 num_points=61) -> np.ndarray:
    """Project M planes into an (M, num_points, 2) array of page offsets."""
    _check_projection(radius_mm, projection)
    if num_points < 3:
        raise ValueError("Great circle needs at least 3 vertices")
    strikes, dips = _angles_batch(strikes_deg, dips_deg)
    # Broadcast the vendor plane's constant longitude across one latitude
    # vector. Its rotated X, Y, Z are exactly the three terms in _project.
    lon = np.deg2rad(90.0 - dips[:, None])
    lat = np.deg2rad(np.linspace(-90.0, 90.0, num_points))
    theta = np.deg2rad(strikes[:, None])
    # Bound each temporary plane array to 32 KiB or one complete circle.
    # Reuse rotated coordinates as scratch and write straight to page offsets.
    result = np.empty((strikes.size, num_points, 2))
    rows = max(1, 4096 // num_points)
    for start in range(0, strikes.size, rows):
        block = slice(start, start + rows)
        x, y, z = sm.sph2cart(lon[block], lat)
        denom, east, up = sm._rotate_x(x, y, z, theta[block])
        denom += 1.0
        if projection == "equal_area":
            np.sqrt(denom, out=denom)
        east *= radius_mm
        up *= -radius_mm
        np.divide(east, denom, out=result[block, :, 0])
        np.divide(up, denom, out=result[block, :, 1])
    horizontal = dips == 0
    if horizontal.any():
        angles = np.linspace(0, 2 * np.pi, num_points - 1, endpoint=False)
        ring = np.column_stack((radius_mm * np.sin(angles), -radius_mm * np.cos(angles)))
        result[horizontal, :-1] = ring
        result[horizontal, -1] = ring[0]
    return result


class MPLStereonetAdapter:
    """The real upstream lon/lat API, not a differently shaped substitute."""
    plane=staticmethod(sm.plane)
    pole=staticmethod(sm.pole)
    line=staticmethod(sm.line)


# ---------------------------------------------------------------------------
# CorelDRAW Batch Plan Generation
# ---------------------------------------------------------------------------

def build_stereonet_plan(
    features: list[StructuralFeature],
    config: StereonetConfig | None = None,
) -> GeologyBatchPlan:
    """Build a validated CorelDRAW batch operation plan for an editable stereonet diagram.

    Components:
    - Outer primitive boundary circle.
    - Center cross and cardinal ticks/labels (N, E, S, W).
    - Optional reference grid (concentric small circles and great circles).
    - Great circle curves for planar features.
    - Marker symbols for poles and lineations.
    - Editable legend with feature labels.
    """
    cfg = config or StereonetConfig()
    if len({f.feature_id for f in features})!=len(features):raise ValueError('Structural feature IDs must be unique')
    builder = GeologyPlanBuilder(layer_prefix=cfg.layer_prefix)

    layer_grid = builder.ensure_layer(f"{cfg.layer_prefix}_Grid")
    layer_axes = builder.ensure_layer(f"{cfg.layer_prefix}_Axes")
    layer_features = builder.ensure_layer(f"{cfg.layer_prefix}_Features")
    layer_text = builder.ensure_layer(f"{cfg.layer_prefix}_Text")

    cx = cfg.origin_x
    cy = cfg.origin_y
    r = cfg.radius_mm

    grid_radii = (
        abs(project_line_to_stereonet(90.0, 90.0 - dip, r, cfg.projection)[0])
        for dip in (30.0, 60.0)
    )
    title = _draw_frame(builder, cfg, layer_grid, layer_axes, layer_text, grid_radii)

    paths = pole_points = None
    # Compute once per feature type, then consume in the original draw order.
    planes = [f for f in features if f.feature_type == "plane" and f.dip is not None
              and (f.strike is not None or f.dip_direction is not None)]
    strikes = [f.strike if f.strike is not None else dip_direction_to_strike(f.dip_direction) for f in planes]
    dips = np.asarray([f.dip for f in planes], dtype=float)
    trends, plunges = planes_to_poles_batch(strikes, dips)
    poles = iter(zip(strikes, trends.tolist(), plunges.tolist()))
    if cfg.plot_great_circles:
        inclined = dips != 0
        curves = generate_great_circles_batch(np.asarray(strikes)[inclined], dips[inclined], r, cfg.projection)
        curves += (cx, cy)
        paths = iter(curves)
    if cfg.plot_poles:
        px, py = project_lines_batch(trends, plunges, r, cfg.projection)
        pole_points = iter(zip((px + cx).tolist(), (py + cy).tolist()))
    lines = [f for f in features if (f.feature_type == "lineation" or f.feature_type == "pole" and cfg.plot_poles)
             and f.trend is not None and f.plunge is not None]
    lx, ly = project_lines_batch([f.trend for f in lines], [f.plunge for f in lines], r, cfg.projection)
    line_points = iter(zip((lx + cx).tolist(), (ly + cy).tolist()))
    feature_summaries, legend = _draw_features(
        builder, cfg, features, layer_features, poles, paths, pole_points, line_points
    )
    _draw_legend(builder, cfg, legend)
    return builder.build(
        description=f"{title} with {len(legend)} plotted features",
        metadata={
            "domain": "structural_geology",
            "projection": cfg.projection,
            "hemisphere": cfg.hemisphere,
            "title": title,
            "plotted_features_count": len(legend),
            "features_count": len(features),
            "features": feature_summaries,
        },
    )
