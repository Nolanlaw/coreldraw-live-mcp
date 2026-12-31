"""Offline Track 3 regression oracles and reproducible in-process timings.

Run with pytest -s to see scalar/reference and optimized times. Timings include
index construction and result materialization. Plot kernels and validated plans
are measured separately, since the latter must also emit editable operations.
"""
from copy import deepcopy
import math
from random import Random
from timeit import repeat
from types import SimpleNamespace as NS

import numpy as np
import pytest
import shapely
from shapely.geometry import Polygon, box

from core import bitmaps, image_reconstruction as images, table_verification as tables, text_flow
from core.contracts import validate_batch
from core.geology import (
    GeologyPlanBuilder, REESeriesConfig, RoseDiagramConfig, SampleGeochem,
    StereonetConfig, StratigraphicColumnConfig, StratigraphicUnit, StructuralFeature,
    ree_series as ree, rose_diagram as rose, stereonet as stereo, stratigraphic_column as strat,
)
from core.geology.layout_avoidance import (
    LabelBox, SpatialCollisionGrid, resolve_1d_vertical_labels, resolve_2d_label_collisions,
)
from core.verification import differences


def _ms(action, number=1):
    return 1000 * min(repeat(action, repeat=3, number=number)) / number


def _speed(name, reference, optimized, minimum=1.0, number=3):
    old = _ms(reference)
    new = _ms(optimized, number)
    gain = old / new
    print(f"\n{name}  {old:.4f} ms -> {new:.4f} ms  {gain:.2f}x")
    assert gain >= minimum, f"{name} measured {gain:.2f}x, expected >= {minimum}x"


def _close(actual, expected):
    np.testing.assert_allclose(actual, expected, atol=1e-12, rtol=0)


def _pairs(labels, gap=0.0):
    pairs = set()
    for i, a in enumerate(labels):
        for j in range(i + 1, len(labels)):
            b = labels[j]
            if (a.x < b.x + b.width + gap and b.x < a.x + a.width + gap
                    and a.y < b.y + b.height + gap and b.y < a.y + a.height + gap):
                pairs.add((i, j))
    return pairs


def test_grid_exact_oracle_and_throughput():
    rng = Random(231)
    labels = [LabelBox(str(i), 0, 0, rng.uniform(-20, 210), rng.uniform(-10, 297),
                       rng.uniform(3, 10), rng.uniform(1, 4)) for i in range(996)]
    labels.extend(LabelBox(str(i), 0, 0, x, -8, 8, 8)
                  for i, x in enumerate([-8, 0, 0, 8.1], 996))
    grid = SpatialCollisionGrid(labels)
    assert grid.overlapping_pairs() == _pairs(labels)
    assert grid.overlapping_pairs(.5) == _pairs(labels, .5)
    assert (996, 997) not in grid.overlapping_pairs()
    assert (997, 998) in grid.overlapping_pairs()
    _speed("1,000 label pairs", lambda: _pairs(labels),
           lambda: SpatialCollisionGrid(labels).overlapping_pairs(), 10, 5)


def test_clustered_labels_keep_fixed_anchors_and_bounds():
    rng = Random(731)
    labels = [LabelBox(str(i), 80 + i / 10, 90 - i / 10, rng.uniform(70, 87), rng.uniform(82, 95),
                       9, 3, text=f"F{i}") for i in range(96)]
    labels.extend([LabelBox("edge", 218, 292, 212, 299, 9, 4),
                   LabelBox("priority", 80, 90, 78, 89, 10, 3, 10)])
    assert _pairs(labels)
    placed = resolve_2d_label_collisions(labels)
    assert not _pairs(placed, .5)
    assert placed == resolve_2d_label_collisions(labels)
    assert placed[-1].bounds == labels[-1].bounds
    for a, b in zip(labels, placed):
        assert (a.label_id, a.text, a.width, a.height) == (b.label_id, b.text, b.width, b.height)
        assert (a.anchor_x, a.anchor_y) == b.leader_line[0]
        assert 0 <= b.x <= b.attach_x <= b.x + b.width <= 210
        assert 0 <= b.y <= b.attach_y <= b.y + b.height <= 297
    with pytest.raises(ValueError):
        resolve_2d_label_collisions(labels, page_bounds=(0, 0, 5, 10))
    corner = [LabelBox(str(i), 0, 0, -1, -1, 10, 5) for i in range(75)]
    spread = resolve_2d_label_collisions(corner, max_iterations=1)
    assert not _pairs(spread, .5) and all(0 <= b.y <= 292 and 0 <= b.x <= 200 for b in spread)


def test_vertical_pava_exact_quadratic_solution_with_clipping():
    # Centres 10, 11 at required spacing 5 move symmetrically to 8, 13.
    assert resolve_1d_vertical_labels([(11, 4), (10, 4)], min_y=0, gap_mm=1) == [(11, 15), (6, 10)]
    assert resolve_1d_vertical_labels([(-3, 2), (10, 4), (45, 2)], min_y=0, max_y=20) == [
        (0, 2), (8, 12), (18, 20)]
    items = [(i / 10, 2 + i % 3) for i in range(200)]
    intervals = resolve_1d_vertical_labels(items, min_y=5, max_y=710)
    assert intervals[0][0] == 5 and intervals[-1][1] <= 710
    for i, (top, bottom) in enumerate(intervals):
        assert bottom - top == items[i][1]
        if i:
            assert top >= intervals[i-1][1] + .5
    with pytest.raises(ValueError, match="Insufficient"):
        resolve_1d_vertical_labels(items, min_y=0, max_y=297)
    fractional = [(0.01 * i, 0.12 + i % 7 / 10) for i in range(500)]
    intervals = resolve_1d_vertical_labels(fractional, min_y=10, gap_mm=0)
    assert all(a[1] <= b[0] for a, b in zip(intervals, intervals[1:]))


def _points(op):
    path = op["paths"][0]
    return [path["start"], *(s["end"] for s in path["segments"])]


def _check_page_width(plan):
    for op in plan.flatten_operations():
        if "bounds" in op:
            b = op["bounds"]
            assert 0 <= b["x"] < b["x"] + b["width"] <= 210
        if "paths" in op:
            assert all(0 <= x <= 210 for x, _ in _points(op))


@pytest.mark.parametrize("projection", ["equal_area", "equal_angle"])
def test_stereonet_500_planes(projection):
    rng = np.random.default_rng(707)
    strikes = rng.uniform(-720, 720, 500)
    dips = rng.uniform(0, 90, 500)
    dips[:4] = [0, 90, 1e-12, 90 - 1e-12]

    def scalar():
        poles = [stereo.plane_to_pole(s, d) for s, d in zip(strikes, dips)]
        points = [stereo.project_line_to_stereonet(t, p, 45, projection) for t, p in poles]
        circles = [stereo.generate_great_circle_points(s, d, 45, projection, 61) for s, d in zip(strikes, dips)]
        return poles, points, circles

    def batch():
        trends, plunges = stereo.planes_to_poles_batch(strikes, dips)
        points = stereo.project_lines_batch(trends, plunges, 45, projection)
        circles = stereo.generate_great_circles_batch(strikes, dips, 45, projection)
        return np.column_stack((trends, plunges)), np.column_stack(points), circles

    expected, actual = scalar(), batch()
    assert actual[2].shape == (500, 61, 2)
    for got, want in zip(actual, expected):
        _close(got, want)
    _speed(f"500 planes {projection}", scalar, batch, 10, 10)
    features = [StructuralFeature(str(i), "plane", s, d) for i, (s, d) in enumerate(zip(strikes, dips))]
    features.insert(100, StructuralFeature("L", "lineation", trend=255, plunge=23))
    cfg = StereonetConfig(projection=projection)
    plan = stereo.build_stereonet_plan(features, cfg)
    ops = {op["name"]: op for op in plan.flatten_operations() if "name" in op}
    assert ("Equal-Area" in plan.metadata["title"]) == (projection == "equal_area")
    assert ops[f"{cfg.layer_prefix}_0_gc"]["op"] == "shape.create_ellipse"
    for i in range(1, 500):
        _close(_points(ops[f"{cfg.layer_prefix}_{i}_gc"]), actual[2][i] + (80, 80))
        pole = ops[f"{cfg.layer_prefix}_{i}_pole"]["bounds"]
        _close([pole["x"] + 1, pole["y"] + 1], actual[1][i] + (80, 80))
    assert f"{cfg.layer_prefix}_L_pt" in ops
    cfg.plot_poles = False
    no_poles = stereo.build_stereonet_plan(features[:1], cfg)
    assert not any(op["op"] == "shape.create_ellipse" and op.get("layer", "").endswith("_Legend")
                   for op in no_poles.flatten_operations())


def test_batch_orientation_contracts():
    assert stereo.generate_great_circles_batch([], [], 10).shape == (0, 61, 2)
    _close(stereo.planes_to_poles_batch([90, 180], 45), [[0, 90], [45, 45]])
    for args in [([0], [91]), ([math.inf], [10]), ([1], [math.nan])]:
        with pytest.raises(ValueError):
            stereo.planes_to_poles_batch(*args)
        with pytest.raises(ValueError):
            stereo.project_lines_batch(*args, 30)
    with pytest.raises(ValueError):
        stereo.generate_great_circles_batch([30], [0], 30, num_points=2)
    with pytest.raises(ValueError):
        stereo.project_lines_batch([45], [23], 10, "unknown")


@pytest.mark.parametrize("mode", ["area", "frequency"])
def test_rose_fine_bins_and_vector_arcs(mode):
    azimuths = np.random.default_rng(490).uniform(0, 360, 100_000)
    cfg = RoseDiagramConfig(bin_width_deg=.1, proportional_to=mode)
    plan = rose.build_rose_diagram_plan(azimuths, cfg)
    bins = plan.metadata["bins"]
    assert len({b["name"] for b in bins}) == len(bins) == 3600
    counts = np.histogram(azimuths, np.arange(3601) / 10)[0]
    assert [b["count"] for b in bins] == counts.tolist()
    ops = {op["name"]: op for op in plan.flatten_operations() if "name" in op}
    for i, b in enumerate(bins):
        fraction = 100 * int(counts[i]) / len(azimuths) / plan.metadata["scale_max_percent"]
        radius = 50 * (math.sqrt(fraction) if mode == "area" else fraction)
        angles = np.linspace(i / 10, (i + 1) / 10, 3)
        expected = [rose.azimuth_to_page_xy(80, 80, radius, a) for a in angles]
        _close(_points(ops[b["name"]])[1:], expected)
    if mode == "area":
        def scalar():
            return [rose.azimuth_to_page_xy(80, 80, 50, a) for a in azimuths]

        def batch():
            return rose.azimuths_to_page_xy_batch(80, 80, 50, azimuths)

        _close(np.column_stack(batch()), scalar())
        _speed("100,000 rose coordinates", scalar, batch, 2)
    assert rose.calculate_circular_stats([350, 10])["mean_azimuth_deg"] == 0.0
    with pytest.raises(ValueError):
        RoseDiagramConfig(bin_width_deg=.01)


@pytest.mark.parametrize("model,kind", [("Chondrite_MS95", "ree"), ("PM_SM89", "spider")])
def test_ree_matrix_objects_and_plotted_coordinates(model, kind):
    elements = ree.ReferenceModelRegistry.get(model)["element_order"]
    values = np.random.default_rng(29).uniform(.5, 2, (200, len(elements)))
    samples = [SampleGeochem(str(i), dict(zip(elements, row))) for i, row in enumerate(values.tolist())]

    def scalar():
        ratios = [ree.normalize_sample(s, model) for s in samples]
        return ratios, [ree.calculate_geochem_anomalies(row) for row in ratios]

    def batch():
        ratios = ree.normalize_samples_batch(samples, model)
        return ratios, ree.calculate_geochem_anomalies_batch(ratios)

    def matrix():
        ratios = ree.normalize_samples_batch(values, model)
        return ratios, ree.calculate_geochem_anomalies_batch(ratios, model)

    ratios, anomalies = scalar()
    obj, arr = batch(), matrix()
    assert obj[0] == ratios
    _close(arr[0], [list(row.values()) for row in ratios])
    _close(arr[1], [list(row.values()) for row in anomalies])
    _close(arr[1], [list(row.values()) for row in obj[1]])
    _speed(f"200 {kind} objects", scalar, batch)
    _speed(f"200 {kind} matrix", scalar, matrix, 10, 20)
    plan = ree.build_ree_series_plan(samples, REESeriesConfig(reference_model=model, diagram_type=kind))
    _check_page_width(plan)
    bounds = plan.metadata["log_bounds"]
    curves = [op for op in plan.flatten_operations() if op.get("name", "").endswith("_seg1")]
    assert len(curves) == 200
    for op, row, meta in zip(curves, ratios, plan.metadata["samples"]):
        assert meta["normalized"] == row
        expected = [(30 + i * 130 / (len(elements) - 1),
                     30 + 85 * (1 - (math.log10(v) - bounds["min"]) / (bounds["max"] - bounds["min"])))
                    for i, v in enumerate(row.values())]
        _close(_points(op), expected)


def test_batch_anomalies_extremes_units_and_missing_data():
    values = [dict.fromkeys(ree.REE_ORDER, x) for x in (1e200, 1e-200, 0, None)]
    expected = [ree.calculate_geochem_anomalies(row) for row in values]
    assert ree.calculate_geochem_anomalies_batch(values) == expected
    assert expected[0] == dict(eu_anomaly=1.0, ce_anomaly=1.0, la_yb_n=1.0)
    with pytest.raises(ValueError):
        ree.calculate_geochem_anomalies_batch([{"Eu": True}])
    with pytest.raises(ValueError):
        ree.normalize_samples_batch(np.ones((2, 14), dtype=bool))
    samples = [SampleGeochem("mixed", {"La": 237, "Ce": "< 0.2", "Sm": {"value": .148, "unit": "ppm"},
                                       "Gd": -1, "Yb": None, "Cs": 34}, unit="ppb")]
    assert ree.normalize_samples_batch(samples) == [ree.normalize_sample(samples[0])]
    assert ree.build_ree_series_plan(samples).metadata["unplotted_elements"] == ["Cs"]
    for table in [ree.CHONDRITE_MS95, ree.CHONDRITE_SM89, ree.CHONDRITE_BOYNTON84, ree.PM_SM89, ree.PM_SM89_PLOTTING]:
        with pytest.raises(TypeError):
            table["La"] = 0


def test_stratigraphic_200_thin_beds_retain_scale_and_monotone_leaders():
    units = [StratigraphicUnit(str(i), "F", "Shale", i * .02, (i + 1) * .02) for i in range(200)]
    units[0].fill_color_rgb = (1, 2, 3)
    plan = strat.build_stratigraphic_column_plan(units[::-1])
    _check_page_width(plan)
    assert len(plan.metadata["callouts"]) == 200
    assert any("Conflicting" in w for w in plan.metadata["warnings"])
    assert any("height" in w for w in plan.metadata["warnings"])
    ops = {op["name"]: op for op in plan.flatten_operations() if "name" in op}
    previous, last_anchor = 0, 0
    for i, (unit, note) in enumerate(zip(units, plan.metadata["callouts"])):
        points = _points(ops[f"Geology_Strat_Unit_{i+1}_{i}"])
        _close([points[0][1], points[2][1]], [28 + 8 * unit.top_depth, 28 + 8 * unit.bottom_depth])
        _close(points[2][1] - points[0][1], .16)
        bounds = ops[note["label_name"]]["bounds"]
        leader = _points(ops[note["leader_name"]])
        assert bounds["y"] >= previous + 1 and leader[0][1] > last_anchor
        _close(leader[0][1], 28 + 4 * (unit.top_depth + unit.bottom_depth))
        _close(leader[-1][1], bounds["y"] + bounds["height"] / 2)
        previous = bounds["y"] + bounds["height"]
        last_anchor = leader[0][1]
    with pytest.raises(ValueError, match="advance"):
        strat.build_stratigraphic_column_plan([StratigraphicUnit("A", "B", "Clay", 1e16, 1e16 + 2)])
    datum = 10**20
    plan = strat.build_stratigraphic_column_plan(
        [StratigraphicUnit("U", "F", "Silt", datum, datum + 1)],
        StratigraphicColumnConfig(show_ruler=False),
    )
    log = next(op for op in plan.flatten_operations() if op.get("layer", "").endswith("_Log"))
    assert _points(log)[2][1] - _points(log)[0][1] == 8


def test_lithology_lookup_uses_cached_specific_names():
    labels = ["fine sandstone", "黏土岩", "角砾岩", "silty claystone", "unspecified"] * 40

    def rebuilding():
        output = []
        for text in labels:
            names = {key: key for key in strat.DEFAULT_LITHOLOGY_COLORS}
            names.update(strat.CHINESE_LITHOLOGY_ALIASES)
            key = next((k for k in sorted(names, key=len, reverse=True) if k in text), None)
            output.append(strat.DEFAULT_LITHOLOGY_COLORS[names[key]] if key else (220, 220, 210))
        return output

    def cached():
        return [strat.get_lithology_color(text) for text in labels]

    assert cached() == rebuilding()
    _speed("200 lithology names", rebuilding, cached, 2, 10)


def test_builder_keeps_identical_indivisible_style_groups_and_validates():
    builder = GeologyPlanBuilder("D")
    for i in range(30):
        builder.add_line((i, 1), (i, 4), layer="L")
        builder.add_rectangle(i, 1, 2, 3, layer="S", fill_rgb=(50, 51, 52), outline_width_mm=.2)
        builder.add_text(3, 4, 6, 4, "x", layer="T")
    plan = builder.build(4)
    assert plan.flatten_operations() == builder.build(250).flatten_operations()
    for batch in plan.batches:
        assert 1 <= len(batch) <= 4 and validate_batch(batch)
        names = {op["name"] for op in batch if "name" in op}
        assert all(op["target"] in names for op in batch if "target" in op)
    builder.add_circle(0, 0, -1)
    with pytest.raises(ValueError, match="validation failed"):
        builder.build()


def _run(start, text, **attributes):
    return dict(Start=start, Length=len(text.encode("utf-16-le")) // 2, Text=text, **attributes)


def _rescan(left, right):
    """Former cut-by-cut scan for an ordinary glyph story."""
    assert "".join(r["Text"] for r in left) == "".join(r["Text"] for r in right)
    cuts = sorted({x for r in left + right for x in (r["Start"], r["Start"] + r["Length"])})
    for lo, hi in zip(cuts, cuts[1:]):
        a = text_flow.slice_runs(left, lo, hi)
        b = text_flow.slice_runs(right, lo, hi)
        if len(a) != 1 or len(b) != 1:
            return {"start": lo, "end": hi, "reason": "incomplete range coverage"}
        before, after = deepcopy(a[0]), deepcopy(b[0])
        if before != after:
            return {"start": lo, "end": hi, "changes": differences(before, after)[:3]}
    return None


def test_1000_rich_runs_fast_paths_and_split_boundaries(monkeypatch):
    style = {"Font": "Arial", "native_styles": {"character": {"latin": {"charset": "0"}}}}
    rows = [_run(i, "a", **style) for i in range(1000)]
    copy = deepcopy(rows)
    merged = [_run(0, "a" * 1000, **style)]
    assert _rescan(rows, copy) is None

    def forbidden(*args, **kwargs):
        pytest.fail("Regular runs must not be rescanned or deep-copied")

    with monkeypatch.context() as patch:
        patch.setattr(text_flow, "slice_runs", forbidden)
        patch.setattr("copy.deepcopy", forbidden)
        assert text_flow.rich_text_difference(rows, copy) is None
        assert text_flow.rich_text_difference(rows, merged) is None
        assert text_flow.rich_text_difference(merged, rows) is None
    _speed("1,000 identical runs", lambda: _rescan(rows, copy),
           lambda: text_flow.rich_text_difference(rows, copy), 50, 50)
    _speed("1,000 split runs", lambda: _rescan(rows, merged),
           lambda: text_flow.rich_text_difference(rows, merged), 50, 10)
    copy[-1].update(Font="Calibri", Position=1, Size=12, Bold=True)
    mismatch = text_flow.rich_text_difference(rows, copy)
    assert mismatch == _rescan(rows, copy) and len(mismatch["changes"]) == 3


@pytest.mark.parametrize("rows,lo,hi", [
    ([_run(0, "A"), _run(2, "B")], 1, 2),
    ([_run(0, "AB"), _run(1, "BC")], 1, 2),
    ([_run(0, "ABC"), _run(1, "B")], 1, 2),
    ([_run(0, "A"), _run(0, "A")], 0, 1),
])
def test_identical_malformed_rich_coverage_is_not_success(rows, lo, hi):
    expected = {"start": lo, "end": hi, "reason": "incomplete range coverage"}
    assert text_flow.rich_text_difference(rows, deepcopy(rows)) == expected == _rescan(rows, rows)


def test_text_story_errors_astral_cuts_and_cr_normalization():
    assert text_flow.rich_text_difference([_run(0, "A")], [_run(0, "B")]) == {
        "path": "/Text", "reason": "story text differs"}
    assert text_flow.rich_text_difference([_run(0, "A")], [_run(1, "A")]) == {
        "path": "/Length", "reason": "story extent differs"}
    assert text_flow.rich_text_difference([_run(2, "a")], [_run(2, "a")]) == {
        "start": 0, "end": 2, "reason": "incomplete range coverage"}
    seq = [_run(0, "乙"), _run(1, "😀"), _run(3, "z")]
    assert text_flow.slice_runs(seq, 0, 4) == [_run(0, "乙😀z")]
    assert text_flow.rich_text_difference(seq, [_run(0, "乙😀z")]) is None
    with pytest.raises(UnicodeDecodeError):
        text_flow.slice_runs(seq, 1, 2)
    native = {"character": {"latin": {"charset": "1"}, "farEast": {"charset": "134"},
                            "RTL": {"charset": "2"}, "outline": {"ink": "K"},
                            "fill": {"type": "1", "primaryColor": "red", "secondaryColor": "unused"}}}
    expected = [_run(0, "A\r\n", native_styles=native)]
    before = deepcopy(expected)
    actual = [_run(0, "A", native_styles=native), _run(1, "\r\n", native_styles=deepcopy(native))]
    char = actual[-1]["native_styles"]["character"]
    for script in ("latin", "farEast", "RTL"):
        char[script]["charset"] = "other"
    char["fill"].pop("secondaryColor")
    assert text_flow.rich_text_difference(expected, actual) is None
    char["fill"]["primaryColor"] = "blue"
    char["outline"]["ink"] = "C"
    assert text_flow.rich_text_difference(expected, actual, verified_control_paints={1})["start"] == 1
    assert text_flow.rich_text_difference(expected, actual, verified_control_paints={1, 2}) is None
    assert expected == before
    char["latin"]["font"] = "Other"
    assert text_flow.rich_text_difference(expected, actual, verified_control_paints={1, 2})["changes"] == [
        {"path": "/native_styles/character/latin/font", "before": None, "after": "Other"}]


def _table(n=40):
    shapes, cells = {}, []
    for r in range(1, n + 1):
        for c in range(1, n + 1):
            sid, tid = f"c{r}-{c}", f"t{r}-{c}"
            story = "矿😀A" if (r, c) == (1, 1) else f"cell{r}.{c}"
            cell = dict(row=r, column=c, visible=True, merged=False, row_span=1, column_span=1,
                        width_mm=10, height_mm=6, content_scope="cell_shape", cell_shape_id=sid,
                        text_shape_id=tid, text=story, placed_shape_ids=[], equal_margins=True,
                        margins_mm=dict(left=1, right=1, top=1, bottom=1))
            cells.append(cell)
            x, y = 10 * c, 6 * r
            shapes[sid] = dict(shape_id=sid, native_type=21, parent_path=["root"],
                               bounds=dict(x=x, y=y, width=10, height=6))
            run = _run(0, story, Font="Arial", Size=9)
            flow = dict(shape_id=tid, chain_shape_ids=[tid], overflow=False, frame_text=story,
                        frame_interval_utf16=dict(start=0, count=run["Length"]),
                        frame_properties={"column_widths_mm": [8]})
            shapes[tid] = dict(shape_id=tid, native_type=6, parent_path=["root", sid], text=story,
                               bounds=dict(x=x + 1, y=y + 1, width=8, height=4), text_overflow=False,
                               text_runs=[run], text_flow=flow, text_style={"Font": "Arial", "Size": 9})
    shapes["root"] = dict(shape_id="root", name="T", native_type=21, parent_path=[],
                          bounds=dict(x=10, y=6, width=n * 10, height=n * 6),
                          table=dict(format="native_table_v1", rows_count=n, columns_count=n,
                                     cells_count=n*n, row_heights_mm=[6]*n, column_widths_mm=[10]*n,
                                     separated_borders=False, cell_spacing_mm=[1, 1], cells=cells))
    return shapes


def _scan_children(shapes):
    children = {}
    for cell in shapes["root"]["table"]["cells"]:
        parent = ("root", cell["cell_shape_id"])
        children[parent] = {sid for sid, shape in shapes.items() if tuple(shape["parent_path"]) == parent}
    return children


def test_1600_cell_validation_and_index_reuse(monkeypatch):
    old = _table()
    new = deepcopy(old)
    cell = new["root"]["table"]["cells"][-1]
    text = new[cell["text_shape_id"]]
    cell["text"] = text["text"] = "edit"
    text["text_runs"] = [_run(0, "edit", Font="Arial", Size=9)]
    text["text_flow"].update(frame_text="edit", frame_interval_utf16={"start": 0, "count": 4})
    op = dict(op="table.set_cell_text", target="root", row=40, column=40, text="edit")
    proof = dict(shape_id="root", table_before=old["root"]["table"], table_after=new["root"]["table"])

    def verify():
        return tables.table_patch_permissions(old, new, [op], [proof])

    children = tables._shape_index(new, "root")[0]
    assert _scan_children(new) == {k: v for k, v in children.items() if len(k) == 2}
    _speed("1,600 cell child lookup", lambda: _scan_children(new), lambda: tables._shape_index(new, "root"), 10)
    calls = []
    original = tables._shape_index

    def counted(shapes, root):
        calls.append(root)
        return original(shapes, root)

    with monkeypatch.context() as patch:
        patch.setattr(tables, "_shape_index", counted)
        permissions, created, deleted = verify()
        assert calls == ["root"]
    assert not created and not deleted and len(permissions) == 3201
    assert "text" in permissions["t40-40"] and "text" not in permissions["t1-1"]
    print(f"\n1,600 cells  grid {_ms(lambda: tables._grid(new, 'root')):.4f} ms  "
          f"full before/after {_ms(verify):.4f} ms")
    for container, key, wrong in [
        (cell, "text", "corrupt"), (cell, "row_span", 2),
        (new["root"]["table"]["row_heights_mm"], 10, 6.5),
        (new["t1-1"]["text_runs"][0], "Length", 3),
        (new["t5-2"], "parent_path", ["root", "c5-3"]),
        (new["t13-5"]["text_style"], "Font", "unauthorized"),
    ]:
        saved = container[key]
        container[key] = wrong
        with pytest.raises(RuntimeError, match="PRESERVATION_FAILED"):
            verify()
        container[key] = saved


def test_table_utf16_partial_allocation_and_missing_keys():
    shapes = _table(2)
    flow = shapes["t1-1"]["text_flow"]
    flow.update(frame_text="矿😀", frame_interval_utf16={"start": 0, "count": 3})
    tables._grid(shapes, "root")
    flow["frame_interval_utf16"]["count"] = 2
    with pytest.raises(UnicodeDecodeError):
        tables._grid(shapes, "root")
    for before, after in [({}, {"style": None}), ({"style": None}, {})]:
        with pytest.raises(RuntimeError, match="unrequested"):
            tables._same_shape(before, after, {"bounds"})


def _image(widths, heights, bpp):
    rng = Random(867)
    tiles = []
    left = 0
    for column, w in enumerate(widths):
        bottom = 0
        for h in heights[column % len(heights)]:
            span = w * bpp if bpp else (w + 7) // 8
            stride = span + rng.randrange(1, 6)
            # Last-row padding is optional. The unused low monochrome bits
            # are deliberately random, including at internal boundaries.
            data = rng.randbytes(stride * (h - 1) + span)
            tiles.append(NS(Left=left, Bottom=bottom, Width=w, Height=h,
                            BytesPerPixel=bpp, BytesPerLine=stride, PixelData=data))
            bottom += h
        left += w
    rng.shuffle(tiles)
    return NS(Width=sum(widths), Height=sum(heights[0]),
              Tiles=NS(Count=len(tiles), Item=lambda i: tiles[i-1]))


def _row_oracle(img):
    records = []
    for i in range(1, img.Tiles.Count + 1):
        t = img.Tiles.Item(i)
        bpp = t.BytesPerPixel
        records.append((t.Left, t.Bottom, t.Width, t.Height, t.BytesPerLine, memoryview(t.PixelData)))
    for y in range(img.Height):
        row = bytearray(img.Width * bpp if bpp else (img.Width + 7) // 8)
        active = sorted((r for r in records if r[1] <= y < r[1] + r[3]), key=lambda r: r[0])
        for left, bottom, width, _, stride, raw in active:
            start = (y - bottom) * stride
            if bpp:
                row[left*bpp:(left+width)*bpp] = raw[start:start + width*bpp]
            else:
                for x in range(width):
                    bit = (raw[start + x // 8] >> (7 - x % 8)) & 1
                    row[(left+x) // 8] |= bit << (7 - (left+x) % 8)
        yield bytes(row)


@pytest.mark.parametrize("bpp", [3, 4, 0])
def test_active_tile_spans_byte_exact_and_fast(bpp):
    image = _image([64 if bpp else 13] * 16, [[64] * 16], bpp)

    def reference():
        return list(_row_oracle(image))

    def optimized():
        return list(bitmaps._canonical_image_rows(image))

    assert optimized() == reference()
    _speed(f"{image.Width}x{image.Height} {bpp*8 or 1}-bit 256 tiles", reference, optimized, 5)


@pytest.mark.parametrize("bpp,widths", [
    (0, [3, 5, 2, 3]), (0, [3, 5, 8, 1, 2, 10, 13]), (0, [13] * 81),
    (0, [1, 2, 3, 4, 5, 6, 7, 8, 9]), (0, [13]), (1, [8, 5]), (4, [11, 16, 3]),
])
def test_staggered_tile_events_and_partial_final_bytes(bpp, widths):
    img = _image(widths, [[3, 40, 26], [16, 34, 19], [69]], bpp)
    assert list(bitmaps._canonical_image_rows(img)) == list(_row_oracle(img))


@pytest.mark.parametrize("fault", ["gap", "overlap", "truncated", "missing_top", "format"])
def test_bitmap_sweep_rejects_incomplete_or_inconsistent_coverage(fault):
    img = _image([8, 8], [[7, 7]], 3)
    tile = next(t for t in map(img.Tiles.Item, range(1, 5)) if t.Left == 8 and t.Bottom == 7)
    if fault == "gap":
        tile.Left += 1
        tile.Width -= 1
    elif fault == "overlap":
        tile.Left -= 1
    elif fault == "truncated":
        tile.PixelData = tile.PixelData[:-1]
    elif fault == "missing_top":
        tile.Height -= 1
    else:
        tile.BytesPerPixel = 4
    with pytest.raises(RuntimeError, match="PIXEL_READBACK_FAILED"):
        list(bitmaps._canonical_image_rows(img))


def test_rgba_full_megapixel_inverse_and_lexicographic_palette():
    rng = np.random.default_rng(425)
    colors = rng.integers(0, 256, (64, 4), dtype=np.uint8)
    colors[:3] = [[5, 2, 8, 0], [5, 2, 8, 1], [0, 0, 255, 255]]
    rows = np.repeat(colors[rng.integers(0, 64, 1024*32)], 32, axis=0)
    rows = rows.reshape(1024, 1024, 4)[::-1].reshape(-1, 4)
    expected, indices = np.unique(rows, axis=0, return_inverse=True)
    palette, inverse = images._rgba_labels(rows)
    np.testing.assert_array_equal(palette, expected)
    np.testing.assert_array_equal(inverse, indices)
    np.testing.assert_array_equal(palette[inverse], rows)
    _speed("1,048,576 RGBA flat fills", lambda: np.unique(rows.view(">u4").ravel(), return_inverse=True),
           lambda: images._rgba_labels(rows))
    rgba = rng.integers(0, 256, (16_384, 4), dtype=np.uint8)[::-1]
    a, b = images._rgba_labels(rgba)
    reference, codes = np.unique(rgba, axis=0, return_inverse=True)
    assert np.array_equal(a, reference) and np.array_equal(b, codes)


def test_ocr_only_and_metadata_only_do_not_extract_regions(monkeypatch):
    from io import BytesIO
    from unittest.mock import Mock
    from PIL import Image

    data = BytesIO()
    Image.new("RGB", (12, 8), "blue").save(data, format="PNG")
    file = Mock()
    file.resolve.return_value = file
    file.read_bytes.return_value = data.getvalue()
    monkeypatch.setattr(images, "Path", lambda path: file)

    def forbidden(*args, **kwargs):
        pytest.fail("Region raster or palette requested with include_regions=False")

    monkeypatch.setattr(images, "_region_labels", forbidden)
    monkeypatch.setattr(images, "_import_rasterio", forbidden)
    monkeypatch.setattr(images, "_build_ocr_engine", lambda *args: (
        "fake", lambda pixels: NS(boxes=[], txts=[], scores=[]), True))
    for engine in ("none", "fake"):
        result = images.analyze_image("input.png", include_regions=False, engine=engine)
        assert result["regions"] == result["palette"] == []
        assert not result["region_count_complete"] and not result["is_truncated"]


def _greedy(primary, secondary):
    candidates = []
    for i, first in enumerate(primary):
        for j, second in enumerate(secondary):
            value = images._polygon_iou(first["quad_mm"], second["quad_mm"])
            if value >= .30:
                candidates.append((-value, i, j))
    result, used = {}, set()
    for neg, i, j in sorted(candidates):
        if j not in used and i not in result:
            result[i] = j, -neg
            used.add(j)
    return result, used


def test_ocr_sweep_retains_exact_greedy_ties_and_skips_disjoint_pairs(monkeypatch):
    def quad(x, y):
        return {"quad_mm": [(x, y), (x+5, y+.1), (x+4.7, y+2), (x-.3, y+1.8)]}

    first = [quad(8 * (i % 12), 4 * (i // 12)) for i in range(84)]
    second = [quad(8 * (i % 12) + .15, 4 * (i // 12)) for i in reversed(range(80))]
    first += [first[0], first[4], quad(1.1, .2)]
    second += [second[-1], quad(1.6, .25), quad(400, 90)]
    expected = _greedy(first, second)
    original = images._polygon_iou
    calls = 0

    def counted(a, b):
        nonlocal calls
        calls += 1
        return original(a, b)

    with monkeypatch.context() as patch:
        patch.setattr(images, "_polygon_iou", counted)
        assert images._match_boxes(first, second) == expected
        assert calls < 2 * len(first)
    _speed("87x83 OCR matching", lambda: _greedy(first, second), lambda: images._match_boxes(first, second), 5)


def _verify_partition(rings, footprint, tolerance):
    original = [Polygon(p[0], p[1:]) for p in rings]
    result = images._simplify_partition(rings, tolerance)
    assert result is not None and len(result) == len(rings)
    rebuilt = [Polygon(p[0], p[1:]) for p in result]
    assert all(p.is_valid for p in rebuilt) and shapely.coverage_is_valid(rebuilt)
    assert shapely.union_all(rebuilt).symmetric_difference(footprint).area == 0
    assert sum(p.area for p in rebuilt) == footprint.area
    for p, q in zip(original, rebuilt):
        assert len(p.interiors) == len(q.interiors)
        assert q.contains(p.representative_point())
    return rebuilt


def test_shared_arc_simplification_and_rebinding_at_scale():
    from rasterio.features import shapes

    raster = np.zeros((8, 12), dtype=np.int32)
    for y, width in enumerate([3, 3, 5, 4, 4, 6, 4, 3]):
        raster[y, :width] = 1
    rings = [g["coordinates"] for g, _ in shapes(raster)]
    a, b = _verify_partition(rings, box(0, 0, 12, 8), .8)
    assert a.intersection(b).area == 0 and len(a.exterior.coords) < len(rings[0][0])
    raster = np.repeat(np.repeat(np.arange(96, dtype=np.int32).reshape(8, 12), 8, axis=0), 8, axis=1)
    raster[2:5, 2:5] = 1000
    mask = np.ones_like(raster, dtype=bool)
    mask[10:12, 10:12] = False
    rings = [g["coordinates"] for g, _ in shapes(raster, mask=mask)]
    footprint = box(0, 0, 96, 64).difference(box(10, 10, 12, 12))
    rebuilt = _verify_partition(rings, footprint, .8)
    assert len(rebuilt) == 97 and sum(len(p.interiors) for p in rebuilt) == 2
