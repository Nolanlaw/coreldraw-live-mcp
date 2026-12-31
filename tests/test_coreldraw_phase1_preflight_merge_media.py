"""Offline regression oracles for print, merge, text, media and export boundaries."""
from copy import deepcopy
import hashlib
import json
import math
import os
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest
import numpy as np
from PIL import Image
from shapely.geometry import Polygon, box
from shapely.ops import unary_union

from core.bitmap_resolution import effective_min_dpi_from_axes, resolution_from_points
from core.production_preflight import assess_document
from core.data_merge import plan_csv_merge
from core.models import ToolResult
from core import bitmaps, image_reconstruction as reconstruction, tables, table_verification, text_flow, text_path
from tools import data_merge as legacy, data_merge_live as merge
from tools import export, smart_layout as layout


def document(*shapes, **page):
    return {"pages": [{"canvas": {"width": 210, "height": 297}, "shapes": list(shapes), **page}]}


@pytest.mark.parametrize("unit,factor", [
    (None, 1), ("mm", 1), ("cm", 10), ("m", 1000), ("in", 25.4), ("inch", 25.4),
    ("inches", 25.4), ("pt", 25.4/72), ("point", 25.4/72), ("points", 25.4/72),
    ("pica", 25.4/6), ("picas", 25.4/6), (0, 0.0001), (1, 25.4), (3, 1), (4, 10), (14, 25.4/72),
])
def test_dimensions_are_compared_in_mm(unit, factor):
    doc = document(canvas=dict(width=210, height=297, unit=unit))
    result = assess_document(doc, expected_page_mm=(210, 297))
    assert result["status"] == ("pass" if factor == 1 else "fail")
    assert assess_document(doc, expected_page_mm=(210*factor, 297*factor))["status"] == "pass"


@pytest.mark.parametrize("unit", ["pixels", "", False, 99])
def test_unknown_unit_is_an_explicit_error(unit):
    result = assess_document(document(canvas=dict(width=210, height=297, unit=unit)))
    assert result["status"] == "fail"
    assert "unsupported" in result["findings"][0]["message"].lower()


def test_truncation_and_inventory_do_not_claim_full_coverage():
    report = assess_document(document({"native_type": 5}, truncated=True))
    assert report["status"] != "pass" and report["snapshot_complete"] is False
    assert "SNAPSHOT_TRUNCATED" in {f["code"] for f in report["findings"]}
    assert report["checks"]["bitmaps"]["coverage"] == "inventory_only"


@pytest.mark.parametrize("paint", [
    {"fill_details": {"fountain": {"stops": [{"color": {"Type": 5, "RGBRed": 1, "RGBGreen": 2, "RGBBlue": 3}}]}}},
    {"fill_details": {"mesh": {"nodes": [{"rgb": [1, 2, 3]}]}}},
    {"fill_details": {"pattern": {"foreground_rgb": [1, 2, 3]}}},
    {"effects": [{"shadow": {"color": {"type": "rgb", "r": 1, "g": 2, "b": 3}}}]},
    {"text_runs": [{"Outline": {"Color": {"rgb": [1, 2, 3]}}}]},
])
def test_nested_color_is_inventoried(paint):
    colors = assess_document(document(paint))["checks"]["colors"]
    assert colors["has_rgb"] and colors["rgb_colors"] == ["R1 G2 B3"]


@pytest.mark.parametrize("spot", [{"Type": 25}, {"type": 25}, {"color_type": "spot"}, {"IsSpot": True}])
def test_native_outline_spot_is_not_other(spot):
    shape = {"outline": {"color": {"Name": "P-X", **spot}}}
    colors = assess_document(document(shape))["checks"]["colors"]
    assert colors["has_spot"] and colors["spot_colors"] == ["P-X"] and not colors["other_colors"]


@pytest.mark.parametrize("shape,option,code", [
    ({"outline": {"width_mm": 0.05}}, {"min_line_width_mm": 0.1}, "line_width_too_thin"),
    ({"fill": {"color": {"cmyk": [90]*4}}}, {"max_total_ink_pct": 300}, "total_ink_exceeded"),
    ({"outline": {"color": {"rgb": [255]*3}}, "OverprintOutline": True},
     {"forbid_white_overprint": True}, "white_overprint"),
    ({"text_runs": [{"fill": {"cmyk": [0]*4, "overprint": True}}]},
     {"forbid_white_overprint": True}, "white_overprint"),
    ({"fill": {"color": {"Type": 2, "c": 0, "m": 0, "y": 0, "k": 0}}, "OverprintFill": True},
     {"forbid_white_overprint": True}, "white_overprint"),
])
def test_print_profile_opt_in(shape, option, code):
    assert assess_document(document(shape))["status"] == "pass"
    result = assess_document(document(shape), **option)
    assert result["status"] == "fail" and code in {f["code"] for f in result["findings"]}


def test_print_limits_exclude_invisible_strokes_and_do_not_round_whites():
    shapes = [{"visible": False, "outline_width_mm": 0.01}, {"outline": {"width_mm": 0.1}},
              {"outline": {"type": 0, "width_mm": 0.01}},
              {"fill": {"overprint": True, "cmyk": [0, 0, 0, 0.01]}}]
    assert assess_document(document(*shapes), min_line_width_mm=0.1, forbid_white_overprint=True)["status"] == "pass"


def test_bleed_per_edge_and_font_policy():
    doc = document({"text": "X", "font": "One"}, TrimBox=[0, 0, 210, 297], BleedBox=[-3, -3, 213, 300])
    def probe(font, text):
        return {"resolved_font": "Two", "missing_glyphs": []}
    options = dict(font_probe=probe, expected_bleed_mm=3)
    assert assess_document(doc, **options)["status"] == "pass"
    assert assess_document(doc, strict_font_substitution=True, **options)["checks"]["fonts"]["status"] == "fail"
    doc["pages"][0]["BleedBox"] = [-2, -3, 214, 300]
    assert assess_document(doc, **options)["checks"]["bleed"]["status"] == "fail"


def test_shear_affects_minimum_effective_resolution():
    pitch = 25.4/300
    x, y = (pitch, 0), (pitch/2, pitch*math.sqrt(3)/2)
    assert effective_min_dpi_from_axes(x, y) == pytest.approx(244.948974)
    resolution = resolution_from_points([(0, 0), x, (x[0]+y[0], y[1]), y], 1, 1)
    shape = {"bitmap": {"effective_resolution": resolution}}
    assert assess_document(document(shape), min_bitmap_dpi=260)["status"] == "fail"


MAP = {"value": [{"page_index": 1, "target": "name"}]}
RECORD = plan_csv_merge("value,file\nlabel,A\n", MAP, "file")["records"][0]


def merge_state(overflow=False):
    return document({"name": "name", "native_type": 6, "editable_text": True,
                     "text": "label", "text_overflow": overflow})


@pytest.mark.parametrize("fault", ["changed", "bind", "snapshot", "overflow"])
def test_unowned_output_is_always_detached_without_save_or_close(monkeypatch, tmp_path, fault):
    live = Mock()
    live.open_existing_document.return_value = ToolResult.ok(session_id="user", opened_new=False)
    live.bind_document_page.return_value = ToolResult.ok()
    if fault == "bind":
        live.bind_document_page.side_effect = RuntimeError("bind")
    monkeypatch.setattr(merge, "live", live)
    close = Mock()
    monkeypatch.setattr(merge, "_close", close)
    snapshot = Mock(return_value=merge_state(fault == "overflow"))
    if fault == "snapshot":
        snapshot.side_effect = RuntimeError("snapshot")
    monkeypatch.setattr(merge, "_snapshot", snapshot)
    monkeypatch.setattr(merge, "_content", lambda *a: "different" if fault == "changed" else "expected")
    error = {"changed": "DATA_MERGE_OUTPUT_CHANGED", "overflow": "DATA_MERGE_TEXT_OVERFLOW"}.get(fault, fault)
    with pytest.raises(RuntimeError, match=error):
        merge._verify_file(tmp_path / "user.cdr", "expected", RECORD, 30)
    live.detach_document.assert_called_once_with("user")
    live.save_current_document.assert_not_called()
    live.close_bound_document.assert_not_called()
    close.assert_not_called()


def test_merge_target_overflow_and_old_readback():
    state = merge_state(True)
    with pytest.raises(RuntimeError, match="DATA_MERGE_TEXT_OVERFLOW"):
        merge._verify_values(state, RECORD)
    del state["pages"][0]["shapes"][0]["text_overflow"]
    merge._verify_values(state, RECORD)


def test_request_ids_durable_before_each_page_submission(monkeypatch, tmp_path):
    template = tmp_path / "source.cdr"
    template.write_bytes(b"native")
    target, manifest_path = tmp_path / "A.cdr", tmp_path / "merge.json"
    record = deepcopy(RECORD)
    record["pages"].append({**record["pages"][0], "page_index": 2})
    seen = []
    def apply(sid, revision, label, ops, request_id, **kwargs):
        saved = json.loads(manifest_path.read_text(encoding="utf8"))
        page = str(len(seen) % 2 + 1)
        assert saved["records"][0]["page_request_ids"][page] == request_id
        seen.append(request_id)
        return ToolResult.ok()
    live = Mock()
    live.open_existing_document.return_value = ToolResult.ok(session_id="task", opened_new=True)
    live.bind_document_page.return_value = live.save_document_as.return_value = ToolResult.ok()
    live.apply_operations.side_effect = apply
    monkeypatch.setattr(merge, "live", live)
    monkeypatch.setattr(merge, "_snapshot", lambda *a: {"pages": merge_state()["pages"] * 2})
    monkeypatch.setattr(merge, "_content", lambda *a: "state")
    monkeypatch.setattr(merge, "_verify_file", lambda *a: "verified")
    monkeypatch.setattr(merge, "_close", Mock())
    for _ in range(2):
        row = {}
        manifest = {"request_id": "job", "records": [row]}
        merge._record(template, merge._sha(template), target, record, row, manifest, manifest_path,
                      tmp_path, 30, None)
    assert seen == ["merge-job-r1-p1", "merge-job-r1-p2"] * 2


@pytest.mark.parametrize("encoding", ["gb18030", "gbk", "utf-8-sig"])
def test_strict_csv_decoding_and_literal_native_values(tmp_path, encoding):
    raw = "value,file\n地质,A\n00123,B\n-12.5,C\n=SUM(A1:A2),D\n".encode(encoding)
    data, template = tmp_path / "input.csv", tmp_path / "source.cdr"
    data.write_bytes(raw)
    template.write_bytes(b"source")
    plan = merge.plan_data_merge(str(template), str(data), MAP, "file", preview_records=4, encoding=encoding)
    assert plan.success and plan.data["data_sha256"] == hashlib.sha256(raw).hexdigest()
    values = ["地质", "00123", "-12.5", "=SUM(A1:A2)"]
    assert [r["pages"][0]["operations"][0]["value"] for r in plan.data["records"]] == values
    assert [r["value"] for r in legacy.read_excel_data(str(data), encoding=encoding).data["records"]] == values
    with pytest.raises(UnicodeDecodeError):
        plan_csv_merge(b"value,file\n\xff,A\n", MAP, "file")


def test_windows_casefolded_filenames_rejected():
    with pytest.raises(ValueError, match="duplicate"):
        plan_csv_merge("value,file\none,SampleA.cdr\ntwo,samplea.CDR\n", MAP, "file")


def test_same_timestamp_same_length_csv_change_stops_next_record(tmp_path, monkeypatch):
    template, data = tmp_path / "template.cdr", tmp_path / "source.csv"
    template.write_bytes(b"source")
    data.write_bytes(b"value,file\n1,A\n2,B\n")
    monkeypatch.setenv("COREL_OUTPUT_ROOT", str(tmp_path))
    seen = []
    def first(*args):
        seen.append(args[3]["row_number"])
        before = data.stat()
        data.write_bytes(b"value,file\n1,A\n3,B\n")
        os.utime(data, ns=(before.st_atime_ns, before.st_mtime_ns))
        args[4].update(status="verified", sha256="saved")
    monkeypatch.setattr(merge, "_record", first)
    result = merge.merge_csv_records(str(template), str(data), MAP, "file", str(tmp_path / "out"),
                                     "job", merge._sha(template), merge._sha(data))
    assert not result.success and "SOURCE_CHANGED" in result.error and seen == [1]


@pytest.mark.parametrize("op", [
    dict(op="table.create", bounds=dict(x=0, y=0, width=80, height=40), rows=2, columns=2,
         initial_texts=[["A", "B"], ["C", "\U00020000"]]),
    dict(op="table.set_cell_text", target="table", row=1, column=1, text="\U00020000"),
])
def test_native_2019_table_text_rejected_at_preflight(op):
    with pytest.raises(ValueError, match="HOST_TEXT_UNSUPPORTED"):
        tables.preflight_table(op)


@pytest.mark.parametrize("axis", ["row", "column"])
@pytest.mark.parametrize("index", [1, 2])
def test_deleting_any_part_of_a_merge_is_rejected_before_execution(axis, index):
    state = dict(rows_count=3, columns_count=3, cells=[
        dict(row=1, column=1, visible=True, merged=True, row_span=2, column_span=2)])
    op = {"op": "table.delete_" + axis, "target": "table", axis+"_index": index}
    with pytest.raises(ValueError, match="merged"):
        tables.preflight_table(op, state)
    tables.preflight_table({**op, axis+"_index": 3}, state)


@pytest.mark.parametrize("axis,measure,key", [("row", "height", "row_heights_mm"),
                                             ("column", "width", "column_widths_mm")])
def test_fixed_table_redistribution_protects_every_remaining_band(axis, measure, key):
    old = dict(row_heights_mm=[10]*3, column_widths_mm=[10]*3)
    op = {"op": f"table.set_{axis}_{measure}", axis+"_index": 1, measure+"_mm": 12, "resize_table": False}
    table_verification._measurements(old, {**old, key: [12, 9, 9]}, op)
    table_verification._measurements({**old, key: [10, 5, 15]}, {**old, key: [12, 4.5, 13.5]}, op)
    with pytest.raises(RuntimeError, match="measurements"):
        table_verification._measurements(old, {**old, key: [12, 1, 17]}, op)


@pytest.mark.parametrize("value,expected", [(None, None), ("missing", None), ("error", None),
                                           (False, False), (-1, True), ("false", None)])
def test_frame_overflow_is_tristate(value, expected):
    class FrameText:
        Type = 1
        Frame = NS(Range=None)
        @property
        def Overflow(self):
            if value == "missing":
                raise AttributeError()
            if value == "error":
                raise RuntimeError("unreadable")
            return value
    shape = NS(StaticID=1, Text=FrameText())
    shape.Text.Frames = NS(Count=1, Item=lambda i: NS(FrameShape=shape))
    assert text_flow.read_text_flow_state(shape)["overflow"] is expected
    if expected is None:
        shape.Text.Frame.IsLast = True
        with pytest.raises(RuntimeError, match="unknown"):
            text_flow.detached_interval_utf16(shape, [shape], "unallocated")


@pytest.mark.parametrize("alias", ["offset", "distance_from_path"])
def test_conflicting_path_options_rejected_in_raw_and_typed_inputs(alias):
    opts = {alias: 2, alias+"_mm": 3}
    for factory in (text_path._normalize_op, text_path.TextPathOptions.model_validate,
                    text_path.FitTextToPath.model_validate):
        with pytest.raises(ValueError, match="Conflicting"):
            factory({"target": "label", "path_target": "road", **opts} if factory == text_path.FitTextToPath.model_validate
                    else {"target": "label", **opts})
    assert text_path.TextPathOptions(target="label", offset=2, offset_mm=2).offset_mm == 2


def test_virtual_bitmap_cannot_bypass_crop_guard():
    with pytest.raises(ValueError, match="Destructive"):
        bitmaps.preflight_bitmap(None, {"op": "bitmap.crop", "destructive": True})


def test_mode_conversion_protects_alpha_pixels():
    before = dict(mode_code=int(bitmaps.BitmapColorMode.RGB), pixel_width=20, pixel_height=30, dpi_x=300, dpi_y=300,
                  transparent=True, cropped=False, crop_envelope_modified=False, crop_curve=None, source_frame=None,
                  content_components={"alpha": "alpha-original", "pixels": "rgb"})
    after = {**before, "mode_code": int(bitmaps.BitmapColorMode.CMYK),
             "content_components": {"alpha": "alpha-original", "pixels": "cmyk"}}
    op = {"op": "bitmap.convert_mode", "mode": "cmyk"}
    bitmaps.verify_bitmap_mutation(before, after, op, {})
    after["content_components"]["alpha"] = "altered"
    with pytest.raises(RuntimeError, match="alpha"):
        bitmaps.verify_bitmap_mutation(before, after, op, {})


def test_simplified_partition_has_no_gaps_or_overlaps(tmp_path):
    path = tmp_path / "partition.png"
    img = Image.new("RGB", (12, 8), "blue")
    for y, width in enumerate([3, 3, 5, 4, 4, 6, 4, 3]):
        for x in range(width):
            img.putpixel((x, y), (255, 0, 0))
    img.save(path)
    original = reconstruction.analyze_image(path, page_width_mm=12)
    result = reconstruction.analyze_image(path, page_width_mm=12, simplify_tolerance_mm=0.8)
    def polygons(analysis):
        return [Polygon(r["polygon_mm"]["exterior"], r["polygon_mm"]["holes"]) for r in analysis["regions"]]
    first, second = polygons(result)
    assert first.intersection(second).area == 0.0
    assert unary_union([first, second]).symmetric_difference(box(0, 0, 12, 8)).area == 0.0
    assert len(first.exterior.coords) < len(polygons(original)[0].exterior.coords)
    assert [r["source_area_pixels"] for r in result["regions"]] == [r["area_pixels"] for r in original["regions"]]


def test_holes_and_triple_junctions_keep_the_same_coverage(tmp_path):
    path = tmp_path / "junction.png"
    img = Image.new("RGB", (12, 12), "white")
    img.paste("blue", (0, 0, 6, 12))
    img.paste("red", (6, 0, 12, 6))
    img.paste("yellow", (2, 3, 4, 8))
    img.save(path)
    result = reconstruction.analyze_image(path, page_width_mm=12, simplify_mm=0.8)
    polygons = [Polygon(r["polygon_mm"]["exterior"], r["polygon_mm"]["holes"]) for r in result["regions"]]
    assert len(polygons) == 4 and sum(len(p.interiors) for p in polygons) == 1
    assert unary_union(polygons).equals(box(0, 0, 12, 12))
    assert sum(p.area for p in polygons) == 144


def test_transparent_rgb_never_spends_visible_palette_budget(tmp_path):
    path = tmp_path / "hidden.png"
    img = Image.new("RGBA", (10, 10), (255, 255, 255, 0))
    img.putpixel((7, 4), (255, 0, 0, 255))
    img.save(path)
    result = reconstruction.analyze_image(path, max_colors=1)
    assert result["palette"] == [[255, 0, 0, 255]]
    assert [region["area_pixels"] for region in result["regions"]] == [1]


def test_uint32_keys_preserve_exact_palette_and_inverse_order():
    rgba = np.random.default_rng(42).integers(0, 256, (1024, 4), dtype=np.uint8)
    rgba[::5] = [3, 4, 5, 0]
    expected, labels = np.unique(rgba[::-1], axis=0, return_inverse=True)
    actual, inverse = reconstruction._rgba_labels(rgba[::-1])
    assert np.array_equal(expected, actual) and np.array_equal(labels, inverse)


def test_ocr_only_skips_palette_and_matches_each_box_once(tmp_path, monkeypatch):
    path = tmp_path / "ocr.png"
    Image.new("RGB", (12, 8), "white").save(path)
    quad = [[0, 0], [5, 0], [5, 5], [0, 5]]
    def engine(name, paths):
        count = 2 if name == "first" else 1
        result = NS(boxes=[quad]*count, txts=["A"]*count, scores=[0.98]*count)
        return name, lambda arr: result, True
    monkeypatch.setattr(reconstruction, "_build_ocr_engine", engine)
    monkeypatch.setattr(np, "unique", Mock(side_effect=AssertionError("unnecessary image deduplication")))
    out = reconstruction.analyze_image(path, include_regions=False, engine="first", compare_engine="other")
    comparison = out["ocr"]["comparison"]
    assert comparison["spatial_agreement_count"] == comparison["text_agreement_count"] == 1
    assert [d["type"] for d in comparison["disagreements"]] == ["primary_only"]
    assert out["palette"] == [] and out["regions"] == [] and not out["region_count_complete"]


def offline_call(action, **kwargs):
    try:
        return {"success": True, "result": action()}
    except Exception as exc:
        return {"success": False, "error": str(exc)}


@pytest.fixture
def drawing(monkeypatch):
    page = NS(SizeWidth=210, Shapes=[])
    doc = NS(ActivePage=page, Pages=[page], Name="invoice", Unit=1)
    connection = NS(app=NS(ActiveDocument=doc), status=NS(connected=True), safe_call=offline_call)
    monkeypatch.setattr(layout, "get_connection", lambda: connection)
    for owner, operations in (
        (layout.document, ["create_document"]),
        (layout.shapes, ["create_rectangle", "create_line"]),
        (layout.text, ["create_text_frame", "set_text_style", "set_text_font_and_size", "set_text_alignment"]),
        (layout.colors, ["set_fill_cmyk", "set_outline", "set_fill_rgb", "set_outline_cmyk",
                         "set_no_fill", "set_no_outline"]),
        (layout.export, ["export_preview_png", "export_pdf", "export_dxf"]),
    ):
        for operation in operations:
            monkeypatch.setattr(owner, operation, Mock(return_value=ToolResult.ok(shape_id="target")))
    monkeypatch.setattr(layout.preflight, "check_text_overflow_all", Mock(return_value=ToolResult.ok(passed=True)))
    return doc


@pytest.mark.parametrize("fail", [False, True])
def test_styling_uses_explicit_cmyk_and_restores_document_units(drawing, fail):
    if fail:
        layout.colors.set_fill_cmyk.return_value = ToolResult.fail("fill rejected")
    result = layout.apply_visual_styling()
    assert result.success is not fail
    c, m, y, k = layout.get_palette("corporate_navy")["header_bg"]
    layout.colors.set_fill_cmyk.assert_called_once_with(c=c, m=m, y=y, k=k, shape_id="target")
    assert drawing.Unit == 1
    if fail:
        assert "fill rejected" in result.error


def test_invoice_rendering_follows_plan_and_overflow_is_rejected_before_creation(drawing):
    args = ("Store", "A001", "2026", "Client", "Address")
    assert not layout.plan_design_layout(item_count=18).success
    assert not layout.create_smart_invoice(*args, items=[{}]*18).success
    layout.document.create_document.assert_not_called()
    plan = layout.plan_design_layout(item_count=3).data["layout"]["blocks"]
    result = layout.create_smart_invoice(*args, items=[{}]*3)
    assert result.success, result.error
    totals = plan["totals_box"]
    assert layout.shapes.create_rectangle.call_args.args == (totals["x"], totals["top_y"], totals["w"], totals["h"])
    assert [call.args[1] for call in layout.shapes.create_line.call_args_list] == [
        plan["table_start_y"] + plan["row_height"]*i for i in range(1, 4)]
    for call in layout.colors.set_fill_cmyk.call_args_list:
        assert not call.args and call.kwargs["shape_id"] == "target"


def test_text_replacement_visits_groups_and_powerclips_and_skips_curves(drawing):
    labels = [NS(Type=6, Text=NS(Story=NS(Text="Name"))) for _ in range(2)]
    curve = NS(Type=3, Text=NS(Story=NS(Text="Name")))
    drawing.ActivePage.Shapes = [curve, NS(Type=7, Shapes=[labels[0], NS(Type=1, PowerClip=NS(Shapes=[labels[1]]))])]
    result = layout.reedit_active_document("name", r"Unit \1")
    assert result.success
    assert [s.Text.Story.Text for s in labels] == [r"Unit \1"] * 2
    assert curve.Text.Story.Text == "Name"


def test_structured_table_outline_is_one_rgb_string_and_failure_propagates(drawing):
    layout.colors.set_outline.return_value = ToolResult.fail("outline failed")
    result = layout.create_structured_table(0, 0, [30], [10, 10], ["A"], [["B"]], line_color_rgb=[1, 2, 3])
    layout.colors.set_outline.assert_called_once_with(shape_id="target", width=0.2, color="1,2,3", color_mode="RGB")
    assert not result.success and "outline failed" in result.error


@pytest.mark.parametrize("fault", ["check", "overflow", "unknown", "preview", "pdf", "dxf"])
def test_layout_propagates_preflight_and_export_failures(drawing, tmp_path, fault):
    if fault == "check":
        layout.preflight.check_text_overflow_all.return_value = ToolResult.fail("check failed")
    elif fault == "overflow":
        layout.preflight.check_text_overflow_all.return_value = ToolResult.ok(passed=False, overflow_count=1)
    elif fault == "unknown":
        drawing.ActivePage.Shapes = [NS(Type=7, Shapes=[NS(Type=6, Text=NS(Type=1, Overflow=None))])]
    else:
        getattr(layout.export, "export_" + ("preview_png" if fault == "preview" else fault)).return_value = (
            ToolResult.fail(fault + " failed"))
    result = layout.inspect_and_export_production(output_dir=str(tmp_path))
    assert not result.success and fault in result.error.lower()
    if fault in ("check", "overflow", "unknown"):
        layout.export.export_preview_png.assert_not_called()


class OfflineDocument:
    def __init__(self):
        self.Unit = 3
        self.FileName = "bound.cdr"
        self.Pages = [NS(Index=i, SizeWidth=90*i, SizeHeight=60, Shapes=[1]*i) for i in (1, 2)]
        for page in self.Pages:
            page.Activate = lambda p=page: setattr(self, "ActivePage", p)
        self.ActivePage = self.Pages[0]
        self.Application = NS(CreateRect=lambda *args: args)
        self.PDFSettings = NS(pdfVersion=8, PublishRange=0, PageRange="1-2", ColorMode=3, IncludeBleed=False,
                              Bleed=0.0, CropMarks=False, TextAsCurves=False, EmbedFonts=True, UseColorProfile=False,
                              ColorProfile=0)
        self.seen = []

    def PublishToPDF(self, path):
        self.seen.append(self.ActivePage.Index)
        Path(path).write_bytes(b"%PDF-1.7\n%%EOF\n")

    def ExportBitmap(self, path, kind, *args):
        def finish():
            self.seen.append(self.ActivePage.Index)
            Image.new("RGB", (37, 19), "red").save(path)
        return NS(Finish=finish)

    def ExportEx(self, *args):
        raise RuntimeError("unsupported filter")

    def Export(self, path, kind, *args):
        self.seen.append(self.ActivePage.Index)
        if kind in (export._CDR_JPEG, export._CDR_PNG):
            Image.new("RGB", (23, 17)).save(path)
            return
        Path(path).write_bytes({
            export._CDR_AI: b"%!PS-Adobe-3.0\n",
            export._CDR_SVG: b'<svg xmlns="http://www.w3.org/2000/svg"/>',
            export._CDR_DXF: b"0\nSECTION\n2\nHEADER\n9\n$ACADVER\n1\nAC1015\n9\n$INSUNITS\n70\n4\n0\nENDSEC\n0\nEOF\n",
        }[kind])


@pytest.mark.parametrize("fmt", ["png", "jpeg", "pdf", "dxf", "svg", "ai"])
def test_nonempty_invalid_export_is_not_format_evidence(tmp_path, fmt):
    path = tmp_path / ("invalid." + fmt)
    path.write_bytes(b"arbitrary bytes")
    assert export._verify_exported(path) == 15
    with pytest.raises(RuntimeError):
        export._verify_exported(path, expected_format=fmt)


@pytest.mark.parametrize("name,suffix", [
    ("export_dxf", "dxf"), ("export_ai", "ai"), ("export_svg", "svg"), ("export_pdf", "pdf"),
    ("export_png", "png"), ("export_jpeg", "jpg"), ("export_preview_png", "png"),
])
def test_explicit_document_and_page_are_used_without_active_lookup(tmp_path, monkeypatch, name, suffix):
    monkeypatch.setattr(export, "get_connection", Mock(side_effect=AssertionError("global document lookup")))
    doc = OfflineDocument()
    path = tmp_path / ("bound." + suffix)
    result = getattr(export, name)(str(path), doc=doc, page=doc.Pages[1])
    assert result.success, result.error
    assert doc.seen == [2] and doc.ActivePage.Index == 1 and result.data["shapes_count"] == 2
    assert result.data["format_verified"] and result.data["file_size"] == path.stat().st_size
    if suffix in ("png", "jpg"):
        assert (result.data["actual_width_px"], result.data["actual_height_px"]) == (37, 19)
        assert (result.data["width_px"], result.data["height_px"]) == (37, 19)
    if suffix == "dxf":
        assert result.data["version"] == "R2000" and result.data["insunits"] == 4
        assert result.data["fallback"] and result.data["degraded"] and result.data["text_as_curves"] is None


@pytest.mark.parametrize("name,suffix", [("export_preview_png", "png"), ("export_png", "png"), ("export_jpeg", "jpg")])
def test_basic_bitmap_fallback_never_claims_unapplied_options(tmp_path, name, suffix):
    doc = OfflineDocument()
    doc.ExportBitmap = Mock(side_effect=RuntimeError("filter unavailable"))
    result = getattr(export, name)(str(tmp_path / ("sample." + suffix)), doc=doc)
    assert result.success and result.data["degraded"] and result.data["fallback_used"]
    assert result.data["dpi"] is None and result.data.get("quality") is None
    assert result.data["actual_width_px"] == 23 and result.data["actual_height_px"] == 17


@pytest.mark.parametrize("contents", [None, b"wrong format"])
def test_stale_valid_export_survives_silent_or_corrupt_write(tmp_path, contents):
    doc = OfflineDocument()
    path = tmp_path / "existing.png"
    Image.new("RGB", (8, 8)).save(path)
    original = path.read_bytes()
    doc.ExportBitmap = lambda fresh, *a: NS(Finish=lambda: Path(fresh).write_bytes(contents) if contents else None)
    result = export.export_preview_png(str(path), doc=doc)
    assert not result.success and path.read_bytes() == original


@pytest.mark.parametrize("kwargs", [dict(color_mode="rgb"), dict(embed_fonts=False)])
def test_pdfx1a_rejects_contradictory_options_before_publish(tmp_path, kwargs):
    doc = OfflineDocument()
    path = tmp_path / "invalid.pdf"
    with pytest.raises(ValueError, match="PDFX1a"):
        export.export_pdf_document(doc, path, pdfx_version="PDFX1a", **kwargs)
    with pytest.raises(ValueError, match="PDFX1a"):
        export.export_pdf(str(path), doc=doc, pdfx_version="PDFX1a", **kwargs)
    assert not path.exists() and not doc.seen


def test_unreadable_legacy_pdf_version_does_not_skip_other_restores(tmp_path):
    class Settings(NS):
        def __getattribute__(self, name):
            if name == "pdfVersion" and vars(self).get("broken"):
                raise RuntimeError("version read failed")
            return super().__getattribute__(name)
    doc = OfflineDocument()
    settings = doc.PDFSettings = Settings(**vars(doc.PDFSettings))
    settings.pdfVersion = 0
    before = vars(settings).copy()
    def publish(path):
        settings.broken = True
        raise RuntimeError("unavailable")
    doc.PublishToPDF = publish
    with pytest.raises(RuntimeError, match="PDF_SETTINGS_RESTORE_FAILED"):
        export.export_pdf_document(doc, tmp_path / "failed.pdf", bleed_mm=2, crop_marks=True, color_mode="cmyk")
    assert all(vars(settings)[k] == v for k, v in before.items() if k != "pdfVersion")


@pytest.mark.parametrize("fail_pages", [(1, 2), (2,), ()])
def test_batch_export_restores_page_and_settings_even_on_all_failures(tmp_path, fail_pages):
    doc = OfflineDocument()
    before = vars(doc.PDFSettings).copy()
    def publish(path):
        i = doc.ActivePage.Index
        assert doc.PDFSettings.PublishRange == 1 and doc.PDFSettings.PageRange == str(i)
        if i in fail_pages:
            raise RuntimeError("publish failed")
        Path(path).write_bytes(b"%PDF-1.5\n%%EOF")
    doc.PublishToPDF = publish
    result = export.batch_export("all", "pdf", str(tmp_path), doc=doc)
    assert result.success == (len(fail_pages) < 2)
    assert doc.ActivePage.Index == 1 and vars(doc.PDFSettings) == before
    records = (result.data if result.success else result.details)["results"]
    assert [r["page"] for r in records if r["status"] == "failed"] == list(fail_pages)


def test_batch_explicit_page_limits_selection_and_restores_active(tmp_path):
    doc = OfflineDocument()
    result = export.batch_export("all", "svg", str(tmp_path), doc=doc, page=doc.Pages[1])
    assert result.success and doc.seen == [2] and doc.ActivePage.Index == 1


def test_character_style_strings_and_native_mesh_colors_follow_print_policy():
    shape = {"text_runs": [{"native_styles": {"character": {
        "fill": {"primaryColor": "RGB255,USER,255,255,255,100,unused", "overprint": "1"},
        "outline": {"color": "CMYK,USER,60,60,60,60,100,unused"}}}}],
        "mesh": {"nodes": [{"color": {"kind": "cmyk", "cmyk_u8": [255, 255, 255, 255]}}]}}
    result = assess_document(document(shape), forbid_white_overprint=True, max_total_ink_pct=300)
    assert result["status"] == "fail"
    assert result["checks"]["colors"]["has_rgb"] and result["checks"]["colors"]["has_cmyk"]
    errors = {item["code"]: item for item in result["findings"]}
    assert errors["total_ink_exceeded"]["total_ink_pct"] == 400
    assert errors["white_overprint"]["field"] == "text_runs"


def test_fill_overprint_does_not_leak_to_white_outline():
    shape = {"OverprintFill": True, "text_runs": [{"fill": {"cmyk": [0, 0, 0, 60]},
                                                   "outline": {"color": {"rgb": [255]*3}}}]}
    assert assess_document(document(shape), forbid_white_overprint=True)["status"] == "pass"


def test_approved_font_alias_and_missing_bleed_evidence():
    def approved(font, text):
        return dict(resolved_font="Localized", missing_glyphs=[], substitution_approved=True)
    doc = document({"text": "X", "font": "Family"})
    assert assess_document(doc, strict_font_substitution=True, font_probe=approved)["status"] == "pass"
    assert assess_document(document(), expected_bleed_mm=3)["status"] == "incomplete"
    doc = document(trim_box_mm=[210, 297], bleed_box_mm=[216, 303])
    assert assess_document(doc, expected_bleed_mm=3)["status"] == "pass"


def test_matching_open_output_is_detached_and_only_the_private_disk_copy_is_closed(tmp_path, monkeypatch):
    path = tmp_path / "old.cdr"
    path.write_bytes(b"saved")
    live = Mock()
    def open_file(name):
        assert Path(name).read_bytes() == b"saved"
        is_copy = Path(name) != path
        return ToolResult.ok(session_id="copy" if is_copy else "user", opened_new=is_copy)
    live.open_existing_document.side_effect = open_file
    live.bind_document_page.return_value = ToolResult.ok()
    monkeypatch.setattr(merge, "live", live)
    monkeypatch.setattr(merge, "_snapshot", Mock(return_value=merge_state()))
    monkeypatch.setattr(merge, "_content", Mock(return_value="state"))
    close = Mock()
    monkeypatch.setattr(merge, "_close", close)
    assert merge._verify_file(path, "state", RECORD, 30) == merge._sha(path)
    live.detach_document.assert_called_once_with("user")
    live.save_current_document.assert_not_called()
    close.assert_called_once_with("copy")
    assert list(tmp_path.iterdir()) == [path]


def test_completed_merge_rechecks_contents_without_rewriting_manifest(tmp_path, monkeypatch):
    template, data = tmp_path / "source.cdr", tmp_path / "labels.csv"
    template.write_bytes(b"native")
    data.write_bytes("value,file\n测试,A\n二,B\n三,C\n".encode("gb18030"))
    monkeypatch.setenv("COREL_OUTPUT_ROOT", str(tmp_path))
    def saved(template, template_hash, path, record, row, *args):
        path.write_bytes(record["values"]["value"].encode())
        row.update(status="verified", sha256=merge._sha(path))
    monkeypatch.setattr(merge, "_record", saved)
    args = (str(template), str(data), MAP, "file", str(tmp_path/"out"), "test", merge._sha(template), merge._sha(data))
    first = merge.merge_csv_records(*args, encoding="gb18030")
    assert first.success and first.data["record_count"] == 3
    writes = Mock(side_effect=AssertionError("unexpected write on completed request"))
    hashes = Mock(wraps=merge._sha)
    monkeypatch.setattr(merge, "_write_manifest", writes)
    monkeypatch.setattr(merge, "_sha", hashes)
    again = merge.merge_csv_records(*args, encoding="gb18030")
    assert again.success and again.data["outputs"] == first.data["outputs"]
    writes.assert_not_called()
    assert sum(call.args[0] == template for call in hashes.call_args_list) <= 2
    assert sum(call.args[0] == data for call in hashes.call_args_list) <= 1


@pytest.mark.parametrize("method,args", [
    ("create_banner_design", ("Header", "subtitle", "CTA")),
    ("create_business_card", ("Name", "Role", "Firm", "123", "email")),
    ("create_flyer_design", ("Title", "subtitle", ["A"], "contact")),
    ("recreate_design_from_image", ("banner", 100, 70, [{"type": "text", "color_cmyk": [2, 3, 4, 5]},
                                                       {"type": "rect"}])),
])
def test_other_layout_paths_use_checked_keyword_fills(drawing, method, args):
    result = getattr(layout, method)(*args)
    assert result.success, result.error
    assert layout.colors.set_fill_cmyk.call_count > 0
    for call in layout.colors.set_fill_cmyk.call_args_list:
        assert not call.args and set(call.kwargs) == {"shape_id", "c", "m", "y", "k"}
    layout.colors.set_fill_cmyk.return_value = ToolResult.fail("ink rejected")
    failed = getattr(layout, method)(*args)
    assert not failed.success and "ink rejected" in failed.error


def test_unverified_resolution_or_missing_alpha_cannot_pass():
    with pytest.raises(ValueError):
        effective_min_dpi_from_axes((1, 0), (2, 0))
    before = dict(mode_code=4, pixel_width=2, pixel_height=1, dpi_x=300, dpi_y=300,
                  transparent=True, cropped=False, crop_envelope_modified=False,
                  crop_curve=None, source_frame=None, content_components={"alpha": None})
    with pytest.raises(RuntimeError, match="alpha"):
        bitmaps.verify_bitmap_mutation(before, {**before, "mode_code": int(bitmaps.BitmapColorMode.CMYK)},
                                       {"op": "bitmap.convert_mode", "mode": "cmyk"}, {})
