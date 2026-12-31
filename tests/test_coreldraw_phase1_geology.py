"""Offline geological oracles: numerical results, editable geometry and replay slices."""
import hashlib
import json
import math
from pathlib import Path

import numpy as np
import pytest

from core.contracts import validate_batch
from core.geology import (
    AnalyteValue, AzimuthType, GeologyPlanBuilder, REESeriesConfig, RoseDiagramConfig,
    SampleGeochem, StereonetConfig, StratigraphicColumnConfig, StratigraphicUnit,
    StructuralFeature, build_rose_diagram_plan, build_stereonet_plan,
    build_stratigraphic_column_plan, calculate_circular_stats,
)
from core.geology import ree_series, rose_diagram
from core.geology.ree_series import (
    CHONDRITE_MS95, PM_SM89, ReferenceModelRegistry, build_ree_series_plan,
    calculate_geochem_anomalies, normalize_sample, unit_conversion_factor,
)
from core.geology.stereonet import (
    generate_great_circle_points, plane_to_pole, project_line_to_stereonet,
)
from core.vendor import mplstereonet_math as sm
from tools.geology import build_plan, plan_geological_diagram


REE = "La Ce Pr Nd Sm Eu Gd Tb Dy Ho Er Tm Yb Lu".split()
SPIDER = "Cs Rb Ba Th U Nb Ta K La Ce Pb Pr Sr Nd P Sm Zr Hf Eu Ti Gd Tb Dy Y Ho Er Tm Yb Lu".split()
MS95 = [0.23700000000000002, .613, .0928, .457, .148, .056299999999999996, .199,
        .0361, .246, .0546, .16, .0247, .161, .0246]
PM89 = [.032, .635, 6.989, .085, .021, .713, .041, 250, .687, 1.775, .185, .276, 21.1,
        1.354, 95, .444, 11.2, .309, .168, 1300, .596, .108, .737, 4.55, .164, .48, .074, .493, .074]
C1 = [.237, .612, .095, .467, .153, .058, .2055, .0374, .254, .0566, .1655, .0255, .170, .0254]
BOYNTON = [.310, .808, .122, .600, .195, .0735, .259, .0474, .322, .0718, .210, .0324, .209, .0322]


def texts(plan):
    return [op["text"] for op in plan.flatten_operations() if "text" in op]


def layer_ops(plan, suffix):
    return [op for op in plan.flatten_operations() if op.get("layer", "").endswith("_" + suffix)]


def assert_width(plan, width=210, margin=0):
    for op in plan.flatten_operations():
        if "bounds" in op:
            b = op["bounds"]
            assert margin <= b["x"] < b["x"] + b["width"] <= width - margin, op
            assert b["height"] > 0
        for path in op.get("paths", []):
            for x, y in [path["start"], *(s["end"] for s in path["segments"])]:
                assert margin <= x <= width - margin and math.isfinite(y), op


def test_units_censoring_and_discontinuities():
    sample = SampleGeochem("S", {
        "La": AnalyteValue(.237, unit="ppm"), "Ce": AnalyteValue(613),
        "Pr": AnalyteValue.parse("< 1"), "Nd": AnalyteValue(.0000457, unit="wt%"),
        "Sm": AnalyteValue(148), "Eu": AnalyteValue(-1), "Gd": AnalyteValue(0),
        "Tb": AnalyteValue.parse("NA"),
    }, unit="ppb")
    values = normalize_sample(sample)
    assert [values[e] for e in ("La", "Ce", "Nd", "Sm")] == pytest.approx([1] * 4)
    assert all(values[e] is None for e in ("Pr", "Eu", "Gd", "Tb", "Dy"))
    assert unit_conversion_factor("wt%", "ppb") == 1e7
    with pytest.raises(ValueError):
        unit_conversion_factor("unspecified")
    plan = build_ree_series_plan([sample])
    segments = [op for op in layer_ops(plan, "Curves") if op["op"] == "shape.create_curve"]
    assert len(segments) == 2 and all(len(s["paths"][0]["segments"]) == 1 for s in segments)
    assert plan.metadata["samples"][0]["assays"]["Pr"]["raw"] == "< 1"
    with pytest.raises(ValueError, match="exclude"):
        build_ree_series_plan([sample], REESeriesConfig(log_min=1, log_max=2))


@pytest.mark.parametrize("scale", [1e200, 1e-200, 1.0])
def test_large_geometric_means(scale):
    result = calculate_geochem_anomalies(dict.fromkeys(("Sm", "Eu", "Gd", "Ce", "La", "Pr", "Yb"), scale))
    assert result == {"eu_anomaly": 1.0, "ce_anomaly": 1.0, "la_yb_n": 1.0}
    result = calculate_geochem_anomalies(dict(Sm=4, Eu=3, Gd=9, Ce=12, La=2, Pr=8, Yb=4))
    assert result == pytest.approx({"eu_anomaly": .5, "ce_anomaly": 3., "la_yb_n": .5})


@pytest.mark.parametrize("invalid", [None, 0, -1, math.nan, math.inf])
def test_invalid_or_unrepresentable_ratio_is_not_a_false_measurement(invalid):
    out = calculate_geochem_anomalies(dict(Sm=invalid, Eu=1, Gd=2, Ce=1, La=invalid, Pr=1, Yb=1))
    assert all(v is None for v in out.values())
    out = calculate_geochem_anomalies(dict(Sm=1e-300, Eu=1e300, Gd=1e-300, Ce=1e-300,
                                           La=1e300, Pr=1e300, Yb=1e-300))
    assert all(v is None for v in out.values())


@pytest.mark.parametrize("fields", [
    {"value": True}, {"value": False}, {"value": None, "censored": 1, "detection_limit": .5},
    {"value": None, "censored": True, "detection_limit": True},
    {"value": 1, "censored": True, "detection_limit": .5},
    {"value": None, "censored": True}, {"value": None, "censored": False, "detection_limit": .5},
    {"value": None, "censored": True, "detection_limit": 0},
    {"value": math.inf}, {"value": 1, "raw_str": "<1"},
    {"value": 2, "raw_str": "1"}, {"value": 1, "raw_str": "NA"},
    {"value": None, "censored": True, "detection_limit": 2, "raw_str": "1"},
])
def test_strict_assays_direct_parse_and_tool(fields):
    with pytest.raises(ValueError):
        AnalyteValue(**fields)
    with pytest.raises(ValueError):
        AnalyteValue.parse(fields)
    with pytest.raises(ValueError):
        build_plan({"kind": "ree", "samples": [{"sample_id": "S", "analytes": {"Eu": fields}}]})


def test_assay_dict_support_and_raw_boolean_rejection():
    for raw in [True, False, {"raw": True}, {"value": 1, "censored": "false"}]:
        with pytest.raises(ValueError):
            AnalyteValue.parse(raw)
        with pytest.raises(ValueError):
            build_plan({"kind": "ree", "samples": [{"sample_id": "S", "analytes": {"La": raw}}]})
    with pytest.raises(ValueError):
        SampleGeochem("S", {"La": True})
    assert AnalyteValue.parse({"value": 5, "unit": "ppb"}) == AnalyteValue(5, unit="ppb")
    censored = AnalyteValue.parse({"raw": "<0.2", "unit": "ppm"})
    assert censored.censored and censored.detection_limit == .2 and censored.unit == "ppm"


def test_fixed_reference_units_and_legacy_values():
    raw = json.loads(Path(ree_series.__file__).with_name("reference_compositions.json").read_text(encoding="utf8"))
    ci = raw["references"]["Chondrite_MS95"]["composition"]
    assert (ci["N"], ci["P"]) == (3180., 1080.)
    assert list(CHONDRITE_MS95.items()) == list(zip(REE, MS95))
    assert list(PM_SM89.items()) == list(zip(SPIDER, PM89))
    assert PM_SM89["La"] == pytest.approx(.687)


@pytest.mark.parametrize("name,order,values,label", [
    ("Chondrite_MS95", REE, MS95, "CI"),
    ("Chondrite_SM89", REE, C1, "C1"),
    ("Chondrite_Boynton84", REE, BOYNTON, "recommended average"),
    ("PM_SM89", SPIDER, PM89, "primitive mantle"),
    ("PM_SM89_Plotting", SPIDER, [.0079, *PM89[1:10], .071, *PM89[11:]], "footnote b"),
])
def test_normalization_conventions_and_digests(name, order, values, label):
    model = ReferenceModelRegistry.get(name)
    assert model["element_order"] == order and model["unit"] == "ppm"
    assert model["composition"] == dict(zip(order, values))
    digest = hashlib.sha256(json.dumps(model["composition"], sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    assert model["composition_sha256"] == digest
    sample = SampleGeochem("S", {k: AnalyteValue(v) for k, v in zip(order, values)})
    cfg = REESeriesConfig(reference_model=name, diagram_type="spider" if order == SPIDER else "ree")
    plan = build_ree_series_plan([sample], cfg)
    assert set(plan.metadata["samples"][0]["normalized"].values()) == {1.}
    assert plan.metadata["reference_sha256"] == digest
    caption = next(op for op in plan.flatten_operations() if op.get("text", "").startswith("Sample / "))
    assert label in caption["text"] and plan.metadata["normalization_convention"] in caption["text"]
    assert caption["bounds"]["width"] == 130 and caption["bounds"]["y"] == 25
    assert_width(plan)


def test_reference_registry_immutability_and_custom_snapshots(monkeypatch):
    registry = ReferenceModelRegistry
    for table in (CHONDRITE_MS95, PM_SM89, registry._registry["PM_SM89"]["composition"]):
        with pytest.raises(TypeError):
            table["La"] = 0
    with pytest.raises(TypeError):
        registry._registry["PM_SM89"] = {}
    data = registry.get("PM_SM89")
    data["composition"]["La"] = 0
    data["element_order"].clear()
    assert registry.get("PM_SM89")["composition"]["La"] == .687
    monkeypatch.setattr(registry, "_registry", registry._registry)
    comp, order = {"La": 2, "Yb": 3}, ["Yb", "La"]
    registry.register_custom("lab", comp, "lab standard", "ppb", order)
    comp["La"] = 5
    order.clear()
    assert registry.get("lab")["element_order"] == ["Yb", "La"]
    assert registry.get("lab")["composition"]["La"] == 2
    with pytest.raises(ValueError):
        registry.register_custom("bool", {"La": True})


def test_spider_audits_omissions_and_honors_custom_title():
    sample = SampleGeochem("A", {k: AnalyteValue(1) for k in ["Cs", "Rb", "Ba", "La"]})
    plan = build_ree_series_plan([sample], REESeriesConfig(diagram_type="spider"))
    assert plan.metadata["applicable_elements"] == REE
    assert set(plan.metadata["unplotted_elements"]) == {"Cs", "Rb", "Ba"}
    assert plan.metadata["warnings"] and "Multi-Element Spider Diagram" in texts(plan)
    assert "REE Normalized Diagram" not in " ".join(texts(plan))
    assert set(plan.metadata["samples"][0]["unplotted_elements"]) == {"Cs", "Rb", "Ba"}
    custom = build_ree_series_plan([sample], REESeriesConfig(diagram_type="spider", reference_model="PM_SM89", title="PM"))
    assert "PM" in texts(custom) and not custom.metadata["unplotted_elements"]


def test_deterministic_palette_and_matching_legend():
    samples = [SampleGeochem(k, {"La": AnalyteValue(i + 1), "Ce": AnalyteValue(1)})
               for i, k in enumerate("ABC")]
    samples.append(SampleGeochem("D", samples[0].analytes, stroke_rgb=(1, 2, 3), marker_rgb=(4, 5, 6)))
    plan = build_ree_series_plan(samples)
    assert plan.flatten_operations() == build_ree_series_plan(samples).flatten_operations()
    assert_width(plan)
    ops = plan.flatten_operations()
    colors = {op["target"]: tuple(op["value"]) for op in ops if op["op"] == "fill.set_rgb"}
    strokes = {op["target"]: tuple(op["rgb"]) for op in ops if op["op"] == "outline.set"}
    curves = layer_ops(plan, "Curves")
    lines = [strokes[op["name"]] for op in curves if "_seg" in op["name"]]
    markers = [colors[op["name"]] for op in curves if op["name"] in colors]
    assert len(set(lines)) == len(set(markers)) == len(samples)
    assert lines[-1] == (1, 2, 3) and markers[-1] == (4, 5, 6)
    assert [colors[op["name"]] for op in layer_ops(plan, "Legend")
            if op["name"] in colors][1:] == markers[::2]
    assert samples[1].stroke_rgb == (40, 80, 160)


@pytest.mark.parametrize("projection,label", [
    ("equal_area", "Schmidt Equal-Area"), ("equal_angle", "Wulff Equal-Angle"),
])
def test_title_and_lower_hemisphere_projection_oracles(projection, label):
    plan = build_stereonet_plan([], StereonetConfig(projection=projection))
    assert f"Stereonet ({label}, Lower Hemisphere)" in texts(plan)
    if projection == "equal_angle":
        assert all("Equal-Area" not in text for text in texts(plan))
    named = build_stereonet_plan([], StereonetConfig(projection=projection, title="Field area A"))
    assert "Field area A" in texts(named)
    assert named.metadata["hemisphere"] == "lower" and named.metadata["projection"] == projection
    radius = 55
    for trend in [-360, -45, 0, 1e-7, 10, 45, 90, 179.99999, 180, 233, 270, 360, 721]:
        for plunge in [0, 1e-7, .0001, 2.5, 30, 45, 60, 89.999, 90]:
            t, p = math.radians(trend), math.radians(plunge)
            denominator = 1 + math.sin(p)
            if projection == "equal_area":
                denominator = math.sqrt(denominator)
            r = radius * math.cos(p) / denominator
            x, y = project_line_to_stereonet(trend, plunge, radius, projection)
            assert math.hypot(x - r * math.sin(t), y + r * math.cos(t)) < 1e-10


@pytest.mark.parametrize("circles,poles", [(True, False), (False, True), (False, False), (True, True)])
def test_legend_only_reflects_drawn_symbols(circles, poles):
    features = [StructuralFeature("F", "plane", dip_direction=120, dip=50, label="Fault"),
                StructuralFeature("L", "lineation", trend=10, plunge=5),
                StructuralFeature("P", "pole", trend=300, plunge=45)]
    cfg = StereonetConfig(plot_great_circles=circles, plot_poles=poles)
    plan = build_stereonet_plan(features, cfg)
    for layer in ("Legend", "Features"):
        symbols = [op["op"] for op in layer_ops(plan, layer)]
        assert symbols.count("shape.create_curve") == int(circles)
        assert symbols.count("shape.create_ellipse") == 1 + 2 * int(poles)
    assert ("Fault" in texts(plan)) == (circles or poles)
    assert ("P" in texts(plan)) == poles
    assert "L" in texts(plan)
    if not (circles or poles):
        hidden = build_stereonet_plan(features[:1], cfg)
        assert not layer_ops(hidden, "Legend")


@pytest.mark.parametrize("projection", ["equal_area", "equal_angle"])
def test_horizontal_plane_is_closed_and_great_circle_follows_rhr(projection):
    feature = StructuralFeature("H", "plane", strike=234, dip=0)
    plan = build_stereonet_plan([feature], StereonetConfig(projection=projection))
    circle = next(op for op in layer_ops(plan, "Features") if op["name"].endswith("_H_gc"))
    assert circle["op"] == "shape.create_ellipse" or circle["paths"][0]["closed"]
    points = generate_great_circle_points(234, 0, 45, projection)
    assert points[0] == points[-1]
    assert all(abs(math.hypot(x, y) - 45) < 1e-10 for x, y in points)
    for strike, dip in [(0, 90), (30, 60), (251, 25)]:
        pts = generate_great_circle_points(strike, dip, 45, projection, 61)
        pole = plane_to_pole(strike, dip)
        assert pole == pytest.approx(((strike - 90) % 360, 90 - dip))
        for index, trend, plunge in [(0, strike + 180, 0), (30, strike + 90, dip), (60, strike, 0)]:
            assert pts[index] == pytest.approx(project_line_to_stereonet(trend, plunge, 45, projection), abs=1e-10)


def test_vendor_broadcast_and_non_mutation():
    lon, lat = sm.plane([0, 90], [45])
    assert lon.shape == lat.shape == (100, 2)
    for i, strike in enumerate([0, 90]):
        expected = sm.plane(strike, 45)
        np.testing.assert_allclose(lon[:, i], expected[0][:, 0])
        np.testing.assert_allclose(lat[:, i], expected[1][:, 0])
    assert sm.plane(20, [45, 90])[0].shape == (100, 2)
    with pytest.raises(ValueError):
        sm.plane([0, 90], [10, 25, 60])
    strikes, dips = np.array([10., 30.]), np.array([120., 60.])
    poles = sm.pole(strikes, dips)
    np.testing.assert_array_equal(strikes, [10., 30.])
    np.testing.assert_array_equal(dips, [120., 60.])
    np.testing.assert_allclose(poles, sm.pole([190, 30], 60))


def test_vendor_degenerate_directions_fail_explicitly_without_nan():
    with np.errstate(all="raise"):
        for args in [(0, 45, 0, 45), (10, 90, 190, 90), (0, 0, 80, 0)]:
            with pytest.raises(ValueError, match="parallel"):
                sm.plane_intersection(*args)
        for func, args in [(sm.cart2sph, (0., 0., 0.)), (sm.vector2pole, (0, 0, 0)),
                           (sm.project_onto_plane, (0, 45, 45, 270)),
                           (sm.mean_vector, ([0., math.pi], [0., 0.])),
                           (sm.fisher_stats, ([0., math.pi], [0., 0.]))]:
            with pytest.raises(ValueError):
                func(*args)
        plunge, _ = sm.plane_intersection(0, 90, 90, 90)
        assert plunge[0] == pytest.approx(90)
        np.testing.assert_allclose(sm.cart2sph(1e200, 0., 1e200), [0, math.pi / 4])
        np.testing.assert_allclose(sm.cart2sph(1e-200, 0., 1e-200), [0, math.pi / 4])
        pts = sm.line(np.linspace(0, 90, 100), np.linspace(0, 360, 100))
        assert np.isfinite(sm.angular_distance(pts, pts)).all()
        assert np.isfinite(sm.project_onto_plane([0, 20], [40, 30], 0, [0, 20])).all()
        assert np.isfinite(sm.fisher_stats([0., 2.8], [0., 0.])[1][1])


@pytest.mark.parametrize("kind,angles,expected", [
    (AzimuthType.DIRECTIONAL, [350, 10], 0.),
    (AzimuthType.AXIAL, [170, 10], 0.),
    (AzimuthType.DIRECTIONAL, [359.99999], 359.99999),
    (AzimuthType.AXIAL, [179.99999], 179.99999),
    (AzimuthType.AXIAL, [10, 190, -170, math.nan], 10.),
    (AzimuthType.DIRECTIONAL, [-90, 270, 630], 270.),
])
def test_circular_wraparound(kind, angles, expected):
    stats = calculate_circular_stats(angles, kind)
    mean = stats["mean_azimuth_deg"]
    assert 0 <= mean < (180 if kind == AzimuthType.AXIAL else 360)
    if expected == 0:
        assert mean == 0.
    assert mean == pytest.approx(expected, abs=1e-10)
    assert stats["count"] == sum(math.isfinite(v) for v in angles)


def test_rose_binning_directional_axial_missing_and_edges():
    starts, ends, counts, n = rose_diagram.bin_azimuth_data([0, 30, -1, 360, math.nan], 30)
    assert n == 4 and starts[0] == 0 and ends[-1] == 360
    assert counts.tolist() == [2, 1] + [0] * 9 + [1]
    _, _, counts, n = rose_diagram.bin_azimuth_data([0, 180, 30, 210], 30, "axial")
    assert n == 4 and counts.tolist() == [2, 2, 0, 0, 0, 0] * 2
    assert calculate_circular_stats([0, 90], "axial")["mean_azimuth_deg"] is None
    _, _, counts, n = rose_diagram.bin_azimuth_data([], .1)
    assert len(counts) == 3600 and n == 0 and not np.any(counts)
    for bad in ([[0, 30]], [math.inf]):
        with pytest.raises(ValueError):
            rose_diagram.bin_azimuth_data(bad)


@pytest.mark.parametrize("width,kind", [
    (1e-300, "directional"), (.05, "directional"), (24, "axial"), (7, "directional"),
    (math.nan, "axial"), (0, "directional"), (True, "directional"),
])
def test_bins_rejected_before_array_allocation(width, kind, monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("array allocation before validating the requested bins")
    for function in ["asarray", "arange", "linspace", "zeros", "histogram"]:
        monkeypatch.setattr(np, function, forbidden)
    with pytest.raises(ValueError):
        RoseDiagramConfig(bin_width_deg=width, azimuth_type=kind)
    with pytest.raises(ValueError):
        rose_diagram.bin_azimuth_data([0], width, kind)


@pytest.mark.parametrize("rings", [0, 51, 1e9, True, 1.2])
def test_rose_ring_limits(rings):
    with pytest.raises(ValueError):
        RoseDiagramConfig(num_grid_rings=rings)


def test_mutated_rose_config_is_checked_before_computation(monkeypatch):
    cfg = RoseDiagramConfig()
    cfg.num_grid_rings = 51
    monkeypatch.setattr(np, "asarray", lambda *args, **kwargs: pytest.fail("unvalidated grid"))
    with pytest.raises(ValueError):
        build_rose_diagram_plan([15], cfg)


def test_unique_subdegree_petals_and_exact_bin_audit():
    plan = build_rose_diagram_plan([.1, .7], RoseDiagramConfig(bin_width_deg=.5))
    names = [op["name"] for op in layer_ops(plan, "Petals")]
    assert names == ["Geology_Rose_rose_petal_0000", "Geology_Rose_rose_petal_0001"]
    bins = [b for b in plan.metadata["bins"] if b["count"]]
    assert [(b["start_deg"], b["end_deg"]) for b in bins] == [(0., .5), (.5, 1.)]
    assert [b["name"] for b in bins] == names
    assert "12.5%" in texts(plan) and "37.5%" in texts(plan)


@pytest.mark.parametrize("mode,label,ratio", [
    ("area", "Scaling: Area-proportional (r ∝ √f)", math.sqrt(2)),
    ("frequency", "Scaling: Frequency-proportional (r ∝ f)", 2),
])
def test_rose_radius_and_frequency_scale_are_declared(mode, label, ratio):
    cfg = RoseDiagramConfig(proportional_to=mode, bin_width_deg=30)
    plan = build_rose_diagram_plan([5, 6, 30, 65], cfg)
    assert label in texts(plan) and plan.metadata["scaling_caption"] == label
    assert plan.metadata["petal_scaling"] == mode
    radii = []
    for op in layer_ops(plan, "Petals"):
        path = op["paths"][0]
        assert path["closed"] and path["start"] == (cfg.origin_x, cfg.origin_y)
        radii.append(math.dist(path["start"], path["segments"][0]["end"]))
    assert radii[0] / radii[1] == pytest.approx(ratio)
    assert radii[0] == pytest.approx(cfg.radius_mm)
    first_ring = next(op for op in layer_ops(plan, "Grid") if op["name"].endswith("ring_1"))
    assert first_ring["bounds"]["width"] == pytest.approx(2 * cfg.radius_mm * (.5 if mode == "area" else .25))


def test_a4_exact_thin_cells_and_traceable_collision_free_callouts():
    units = [StratigraphicUnit("T1", "Upper", "Shale", 0, .02),
             StratigraphicUnit("T2", "Lower", "Coal", .02, .04, weathering_resistance=.5),
             StratigraphicUnit("T3", "Base", "Sandstone", .04, 2, description="coarse sand")]
    plan = build_stratigraphic_column_plan(units[::-1])
    assert_width(plan, margin=10)
    header = next(op["bounds"] for op in plan.flatten_operations() if op.get("text") == "Depth (m)")
    assert header["width"] > 14.1488 and header["height"] > 2.7724
    boxes = [op["bounds"] for op in layer_ops(plan, "Grid") if "bounds" in op]
    rows = [[b for b in boxes if b["y"] == pytest.approx(48 + u.top_depth * 8)
             and b["width"] != 20] for u in units]
    for row, u in zip(rows, units):
        assert len(row) == 4
        for b in row:
            assert b["height"] == (u.bottom_depth - u.top_depth) * 8
    assert rows[0][0]["height"] == .16
    for upper, lower in zip(rows, rows[1:]):
        for a, b in zip(upper, lower):
            assert a["y"] + a["height"] == pytest.approx(b["y"], abs=1e-12)
    logs = layer_ops(plan, "Log")
    assert len(logs) == 3
    for log, unit in zip(logs, units):
        path = log["paths"][0]
        assert path["closed"] and path["start"][1] == pytest.approx(48 + unit.top_depth * 8)
        assert path["segments"][1]["end"][1] == pytest.approx(48 + unit.bottom_depth * 8)
    assert logs[1]["paths"][0]["segments"][0]["end"][0] - logs[1]["paths"][0]["start"][0] == 22.5
    names = {op["name"]: op for op in plan.flatten_operations() if "name" in op}
    notes = plan.metadata["callouts"]
    assert len(notes) == 2
    last_bottom = 0
    for i, (note, unit) in enumerate(zip(notes, units)):
        label, leader = names[note["label_name"]], names[note["leader_name"]]
        assert note["unit_id"] == unit.unit_id and note["number"] == i + 1
        assert all(token in label["text"] for token in (unit.unit_id, unit.formation, unit.lithology, str(i + 1)))
        assert leader["paths"][0]["start"][1] == pytest.approx(48 + (unit.top_depth + unit.bottom_depth) * 4)
        box = label["bounds"]
        assert box["y"] > last_bottom
        assert leader["paths"][0]["segments"][-1]["end"][1] == pytest.approx(box["y"] + box["height"] / 2)
        last_bottom = box["y"] + box["height"]
    assert min(op["bounds"]["y"] for op in layer_ops(plan, "Legend")) > last_bottom
    assert all(b["y"] >= 10 and b["y"] + b["height"] <= 287
               for b in (op["bounds"] for op in plan.flatten_operations() if "bounds" in op))


@pytest.mark.parametrize("page,margin,origin", [(210, 10, 25), (180, 8, 80), (297, 12, -2)])
def test_column_reflows_on_declared_page_and_preserves_gaps(page, margin, origin):
    units = [StratigraphicUnit(str(i), "M", f"Rock {i}", i * .5, i * .5 + .02) for i in range(9)]
    cfg = StratigraphicColumnConfig(page_width_mm=page, margin_mm=margin, origin_x=origin)
    plan = build_stratigraphic_column_plan(units, cfg)
    assert_width(plan, width=page, margin=margin)
    entries = layer_ops(plan, "Legend")
    assert len([op for op in entries if op.get("text", "").startswith("Rock ")]) == len(units)
    assert len({op["bounds"]["y"] for op in entries if op.get("text", "").startswith("Rock ")}) > 1
    assert [op["paths"][0]["start"][1] for op in layer_ops(plan, "Log")] == [48 + i * 4 for i in range(9)]
    assert len(plan.metadata["callouts"]) == 9


def test_ruler_steps_must_advance_and_remain_bounded():
    unit = StratigraphicUnit("H", "M", "Shale", 1e16, 1e16 + 2)
    with pytest.raises(ValueError, match="representable|advance"):
        build_stratigraphic_column_plan([unit])
    no_ruler = build_stratigraphic_column_plan([unit], StratigraphicColumnConfig(show_ruler=False))
    assert_width(no_ruler)
    for step in (1e-5, 1e-320):
        with pytest.raises(ValueError, match="10000"):
            build_stratigraphic_column_plan([StratigraphicUnit("S", "M", "Shale", 0, 1)],
                                            StratigraphicColumnConfig(ruler_tick_interval=step))
    with pytest.raises(ValueError):
        StratigraphicColumnConfig(ruler_tick_interval=math.inf)
    cfg = StratigraphicColumnConfig(ruler_tick_interval=.1, scale_mm_per_unit=50)
    plan = build_stratigraphic_column_plan([StratigraphicUnit("U", "", "Clay", 0, .3)], cfg)
    ticks = [op["paths"][0]["start"][1] for op in layer_ops(plan, "Grid") if "paths" in op]
    assert ticks == pytest.approx([48, 53, 58, 63])


def test_same_lithology_distinct_swatches_and_warning():
    colors = [[245, 115, 0], [55, 105, 155], [245, 115, 0]]
    plan = build_plan({"kind": "stratigraphic_column", "units": [
        {"unit_id": str(i), "formation": "M", "lithology": "Sandstone", "top_depth": i, "bottom_depth": i + 1,
         "fill_color_rgb": color} for i, color in enumerate(colors)]})
    legend = layer_ops(plan, "Legend")
    assert [op.get("text") for op in legend].count("Sandstone") == 2
    names = {op["name"] for op in legend}
    swatches = [op["value"] for op in plan.flatten_operations()
                if op["op"] == "fill.set_rgb" and op["target"] in names]
    assert swatches[1:] == colors[:2]
    assert any("Sandstone" in message for message in plan.metadata["warnings"])
    assert_width(plan)


def assert_atomic(batches, limit):
    for batch in batches:
        assert 1 <= len(batch) <= limit and validate_batch(batch)
        local = set()
        for op in batch:
            if op["op"].startswith("shape.create_"):
                local.add(op["name"])
            elif op["op"].startswith(("fill.", "outline.")):
                assert op["target"] in local, op


@pytest.mark.parametrize("limit", [3, 4, 5, 7, 199, 200, 250])
def test_atomic_primitive_batches_preserve_order(limit):
    builder = GeologyPlanBuilder()
    layer = builder.ensure_layer("Test")
    for i in range(30):
        builder.add_rectangle(i, 0, 2, 1, fill_rgb=(1, 2, 3), outline_width_mm=.2, layer=layer)
        builder.add_line((0, i), (10, i), layer=layer)
        builder.add_circle(i, 10, 1, layer=layer, fill_rgb=(3, 2, 1), outline_width_mm=.2)
        builder.add_text(i, 10, 20, 5, "sample", layer=layer)
    plan = builder.build(limit)
    assert len(plan.batches) > 1
    assert_atomic(plan.batches, limit)
    assert plan.total_operations == 301
    assert plan.flatten_operations() == builder.build(250).flatten_operations()
    for invalid in (0, 2, 251):
        with pytest.raises(ValueError):
            builder.build(invalid)


def test_tool_exports_matching_digest_and_exact_replay_ranges(tmp_path, monkeypatch):
    monkeypatch.setenv("COREL_OUTPUT_ROOT", str(tmp_path))
    source, target = tmp_path / "source.json", tmp_path / "plot.json"
    raw = {"kind": "spider", "config": {"reference_model": "PM_SM89_Plotting"},
           "samples": [{"sample_id": str(i), "analytes": dict.fromkeys(SPIDER, 1)} for i in range(8)]}
    source.write_text(json.dumps(raw), encoding="utf8")
    original = source.read_bytes()
    result = plan_geological_diagram(str(source), str(target))
    assert result.success, result.error
    assert source.read_bytes() == original
    meta = json.loads(target.with_suffix(".metadata.json").read_bytes())
    ops = json.loads(target.read_bytes())
    assert hashlib.sha256(target.read_bytes()).hexdigest() == meta["operations_sha256"] == result.data["operations_sha256"]
    assert hashlib.sha256(original).hexdigest() == meta["input_sha256"]
    assert len(ops) == meta["operation_count"] == result.data["operation_count"]
    assert result.data["batch_ranges"] == meta["batch_ranges"]
    batches = []
    for span in meta["batch_ranges"]:
        start, size = span["offset"], span["count"]
        assert start == sum(map(len, batches))
        batches.append(ops[start:start + size])
        assert len(batches[-1]) == size
    assert len(batches) > 3 and sum(map(len, batches)) == len(ops)
    assert batches == json.loads(json.dumps(build_plan(raw).batches))
    assert_atomic(batches, 250)


def test_json_tool_boolean_rejection_has_no_outputs(tmp_path, monkeypatch):
    monkeypatch.setenv("COREL_OUTPUT_ROOT", str(tmp_path))
    source, target = tmp_path / "source.json", tmp_path / "plan.json"
    source.write_text(json.dumps({"kind": "ree", "samples": [
        {"sample_id": "S", "analytes": {"Eu": {"value": True}}}]}), encoding="utf8")
    result = plan_geological_diagram(str(source), str(target))
    assert not result.success and "assay" in result.error.lower()
    assert not target.exists() and not target.with_suffix(".metadata.json").exists()


def test_wrapped_decimal_edges_agree_without_promoting_values_below_the_edge():
    for kind, period in [("directional", 360), ("axial", 180)]:
        just_below = math.nextafter(.7, 0)
        _, _, counts, n = rose_diagram.bin_azimuths([.7, period + .7, just_below], .1, kind)
        assert n == 3 and counts[6] == 1 and counts[7] == 2
        if kind == "axial":
            np.testing.assert_array_equal(counts[:1800], counts[1800:])


def test_ring_limits_and_layer_order_for_a_north_petal():
    plan = build_rose_diagram_plan([5] * 11 + [45] * 9)
    assert plan.metadata["scale_max_percent"] == 55
    ops = plan.flatten_operations()
    petals = [i for i, op in enumerate(ops) if "_rose_petal_" in op.get("name", "")]
    labels = [i for i, op in enumerate(ops) if "_rose_ring_lbl_" in op.get("name", "")]
    assert max(petals) < min(labels)
    assert all(ops[i]["layer"].endswith("_Labels") for i in labels)
    assert "55%" in texts(plan)


def test_measured_header_clearances_and_thin_contact_strokes():
    units = [StratigraphicUnit("A", "M", "Claystone", 0, 1),
             StratigraphicUnit("B", "M", "Coal", 1, 1.02),
             StratigraphicUnit("C", "M", "Sandstone", 1.02, 3)]
    plan = build_stratigraphic_column_plan(units)
    ops = plan.flatten_operations()
    lith_header = next(op for op in ops if op.get("text") == "Lithology / Th (m)")
    assert lith_header["bounds"]["width"] > 24.1
    contacts = {op["name"] for op in layer_ops(plan, "Log")}
    strokes = [op["width_mm"] for op in ops if op["op"] == "outline.set" and op["target"] in contacts]
    assert len(strokes) == 3 and max(strokes) < .08
    for projection in ("equal_area", "equal_angle"):
        title = next(op for op in build_stereonet_plan([], StereonetConfig(projection=projection)).flatten_operations()
                     if op.get("name", "").endswith("_MainTitle"))
        assert title["bounds"]["width"] > 100


def test_series_styles_remain_distinct_past_the_first_palette():
    samples = [SampleGeochem(str(i), {"La": AnalyteValue(i + 1)}) for i in range(41)]
    plan = build_ree_series_plan(samples)
    colors = [s["style"]["stroke_rgb"] for s in plan.metadata["samples"]]
    assert len(set(colors)) == len(samples)
    assert_width(plan)
