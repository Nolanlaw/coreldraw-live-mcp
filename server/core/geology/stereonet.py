"""Editable stereonets using the unmodified MIT mplstereonet numerical kernel.

The final projection adapts the upstream Lambert/Stereographic transform into
page millimetres. North is up, azimuth clockwise, and the lower hemisphere is
explicit. See core/vendor/provenance.json and the retained upstream license.
"""
from __future__ import annotations
import math
from typing import Literal
import numpy as np
from core.vendor import mplstereonet_math as sm
from .models import StructuralFeature,StereonetConfig,GeologyBatchPlan
from .plan_builder import GeologyPlanBuilder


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
    if not math.isfinite(trend_deg) or not math.isfinite(plunge_deg) or not 0<=plunge_deg<=90 or radius_mm<=0:
        raise ValueError('Lower-hemisphere trend/plunge and positive radius are required')
    x,y=_project(*sm.line(float(plunge_deg),float(trend_deg)),radius_mm,projection)
    return float(x[0]),float(y[0])


def project_lower_hemisphere_equal_area(trend_deg,plunge_deg,radius_mm):
    return project_line_to_stereonet(trend_deg,plunge_deg,radius_mm,'equal_area')


def project_lower_hemisphere_equal_angle(trend_deg,plunge_deg,radius_mm):
    return project_line_to_stereonet(trend_deg,plunge_deg,radius_mm,'equal_angle')


def generate_great_circle_points(strike_deg,dip_deg,radius_mm,projection='equal_area',num_points=73):
    _orientation(strike_deg,dip_deg)
    if num_points<3:raise ValueError('Great circle needs at least3 vertices')
    if dip_deg==0:
        t=np.linspace(0,2*np.pi,num_points)
        return [(float(radius_mm*np.sin(a)),float(-radius_mm*np.cos(a))) for a in t]
    x,y=_project(*sm.plane(float(strike_deg)%360,float(dip_deg),segments=num_points),radius_mm,projection)
    return [(float(a),float(b)) for a,b in zip(x[:,0],y[:,0])]


great_circle_path=generate_great_circle_points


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
    layer_legend = builder.ensure_layer(f"{cfg.layer_prefix}_Legend")

    cx = cfg.origin_x
    cy = cfg.origin_y
    r = cfg.radius_mm

    # Title
    proj_name = "Schmidt Equal-Area" if cfg.projection == "equal_area" else "Wulff Equal-Angle"
    builder.add_text(
        x=cx - r,
        y=cy - r - 12.0,
        width=r * 2.0,
        height=6.5,
        text=f"{cfg.title} ({proj_name})",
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
        for dip_angle in (30.0, 60.0):
            plunge = 90.0 - dip_angle
            # Point due east to find radius
            dx, _ = project_line_to_stereonet(90.0, plunge, r, cfg.projection)
            sub_r = abs(dx)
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

    # 3. Plot Structural Features
    feature_summaries = []
    for idx, feat in enumerate(features):
        stroke = feat.stroke_rgb
        marker_c = feat.marker_rgb

        # Handle planes: Great circle and/or pole
        if feat.feature_type == "plane":
            strike = feat.strike
            dip = feat.dip
            if strike is None and feat.dip_direction is not None:
                strike = dip_direction_to_strike(feat.dip_direction)
            if strike is None or dip is None:
                continue

            # Great Circle
            if cfg.plot_great_circles:
                pts = generate_great_circle_points(
                    strike_deg=strike,
                    dip_deg=dip,
                    radius_mm=r,
                    projection=cfg.projection,
                    num_points=61,
                )
                abs_pts = [(cx + dx, cy + dy) for dx, dy in pts]
                builder.add_polyline(
                    points=abs_pts,
                    closed=False,
                    layer=layer_features,
                    fill_rgb=None,
                    outline_width_mm=0.35,
                    outline_rgb=stroke,
                    name=f"{cfg.layer_prefix}_{feat.feature_id}_gc",
                )

            # Pole to plane
            p_trend, p_plunge = plane_to_pole(strike, dip)
            if cfg.plot_poles:
                p_dx, p_dy = project_line_to_stereonet(p_trend, p_plunge, r, cfg.projection)
                builder.add_circle(
                    cx=cx + p_dx,
                    cy=cy + p_dy,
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
            dx, dy = project_line_to_stereonet(trend, plunge, r, cfg.projection)
            builder.add_circle(
                cx=cx + dx,
                cy=cy + dy,
                radius=1.0,
                layer=layer_features,
                fill_rgb=marker_c,
                outline_width_mm=0.2,
                outline_rgb=(0, 0, 0),
                name=f"{cfg.layer_prefix}_{feat.feature_id}_pt",
            )
            feature_summaries.append({
                "feature_id": feat.feature_id,
                "type": feat.feature_type,
                "trend": trend,
                "plunge": plunge,
                "label": feat.label,
            })

    # 4. Legend
    if features:
        leg_x = cx + r + 10.0
        leg_y = cy - r
        leg_w = 46.0
        leg_h = 8.0 + len(features) * 5.5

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
        for i, feat in enumerate(features):
            fy = leg_y + 6.5 + i * 5.5
            if feat.feature_type == "plane" and cfg.plot_great_circles:
                builder.add_line(
                    start=(leg_x + 3.0, fy + 2.0),
                    end=(leg_x + 9.0, fy + 2.0),
                    layer=layer_legend,
                    outline_width_mm=0.35,
                    outline_rgb=feat.stroke_rgb,
                )
            builder.add_circle(
                cx=leg_x + 6.0,
                cy=fy + 2.0,
                radius=0.9,
                layer=layer_legend,
                fill_rgb=feat.marker_rgb,
                outline_width_mm=0.15,
                outline_rgb=(0, 0, 0),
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

    return builder.build(
        description=f"Stereonet diagram: {cfg.title} ({proj_name}) with {len(features)} features",
        metadata={
            "domain": "structural_geology",
            "projection": cfg.projection,
            "features_count": len(features),
            "features": feature_summaries,
        },
    )
