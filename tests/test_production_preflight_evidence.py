"""Independent checks for false-clean results and real native field contracts."""
from copy import deepcopy
import json
import pytest
from core.production_preflight import assess_document


def document(shape=None):
    return {"pages": [{"canvas": {"width": 210, "height": 297}, "shapes": [] if shape is None else [shape]}]}


def text_shape():
    return {"native_type": 6, "shape_id": "label", "parent_path": [], "text": "AB",
            "text_overflow": False, "text_style": {"Font": "Arial"},
            "text_runs": [{"Start": 0, "Length": 2, "Text": "AB", "Font": "Arial"}]}


@pytest.mark.parametrize("value", [0, 1, "false", [], {}])
def test_only_explicit_boolean_overflow_is_verified(value):
    shape = text_shape()
    shape["text_overflow"] = value
    report = assess_document(document(shape), font_probe=lambda f, t: {"resolved_font": f, "missing_glyphs": []})
    assert report["checks"]["text_overflow"]["status"] == "incomplete"


@pytest.mark.parametrize("response", [{}, {"resolved_font": "Arial"}, {"missing_glyphs": None},
    {"resolved_font": "Arial", "missing_glyphs": ""}, {"resolved_font": "Arial", "missing_glyphs": [], "status": "unsupported"}])
def test_partial_font_probe_cannot_report_clean_coverage(response):
    report = assess_document(document(text_shape()), font_probe=lambda f, t: response)
    assert report["checks"]["fonts"]["status"] == "incomplete"


@pytest.mark.parametrize("runs", [[{}], ["invalid"], [{"Text": "A", "Font": "Arial"}]])
def test_incomplete_run_text_does_not_hide_the_remaining_story(runs):
    shape = text_shape()
    shape["text_runs"] = runs
    report = assess_document(document(shape), font_probe=lambda f, t: {"resolved_font": f, "missing_glyphs": []})
    assert report["checks"]["fonts"]["status"] == "incomplete"


def test_native_cmyk_type_two_is_process_color_even_with_an_ordinary_name():
    report = assess_document(document({"native_type": 1, "shape_id": "box", "fill": {"type": 1,
        "color": {"Type": 2, "Name": "unnamed color", "CMYKCyan": 70, "CMYKMagenta": 0, "CMYKYellow": 35, "CMYKBlack": 0}}}))
    assert report["checks"]["colors"]["counts"]["cmyk"] == 1
    assert report["checks"]["colors"]["counts"]["spot"] == 0


@pytest.mark.parametrize("snapshot", [{"pages": []}, {"pages": [None]},
    {"pages": [{"canvas": {"width": 210, "height": 297}}]},
    {"pages": [{"canvas": {"width": 210, "height": 297}, "shapes": [None]}]}])
def test_incomplete_snapshot_structure_is_rejected(snapshot):
    with pytest.raises((ValueError, TypeError)):
        assess_document(snapshot)


def test_invalid_native_numbers_still_produce_strict_json():
    value = document({"native_type": 5, "shape_id": "photo", "bitmap": {"dpi_x": float("nan"), "dpi_y": 0}})
    value["pages"][0]["canvas"]["width"] = float("nan")
    report = assess_document(value, min_bitmap_dpi=300)
    assert report["status"] == "fail"
    json.dumps(report, allow_nan=False)


def test_mixed_native_font_runs_are_probed_individually_without_mutation():
    value = document(text_shape())
    value["pages"][0]["shapes"][0]["text_runs"] = [
        {"Start": 0, "Length": 1, "Text": "A", "Font": "Arial"},
        {"Start": 1, "Length": 1, "Text": "B", "Font": "SimSun"}]
    original, observed = deepcopy(value), []
    def probe(font, text):
        observed.append((font, text))
        return {"requested_font": font, "resolved_font": font, "missing_glyphs": []}
    assert assess_document(value, font_probe=probe)["status"] == "pass"
    assert observed == [("Arial", "A"), ("SimSun", "B")]
    assert value == original
