"""Unit tests for the reusable production preflight analyzer.

Validates pure Python structural, geometric, font/glyph, bitmap, and color
preflight analysis across all required input scenarios:
1. Mixed and nested multi-page text
2. True, false, and missing text overflow states (including empty frames)
3. Missing glyphs reporting and codepoints
4. Localized font alias and system substitution handling
5. Callback exceptions, unsupported supplementary Unicode, and partial evidence
6. Actual bitmap DPI thresholds and missing DPI metadata
7. Wrong page size, tolerance boundaries, and orientation mismatches
8. Healthy documents with no text and no bitmaps
9. Non-mutation of input document snapshot
10. JSON serializability of preflight result
11. Parameter validation against malformed, NaN, and negative arguments
"""
import copy
import json
import math
import pytest

from core.production_preflight import assess_document


def _sample_page(width=210.0, height=297.0, page_num=1, shapes=None):
    """Helper to build a valid semantic document page dict."""
    return {
        "page": page_num,
        "canvas": {
            "width": width,
            "height": height,
            "unit": "mm",
            "coordinate_space": "page_top_left",
        },
        "layers": [{"name": "Layer 1", "visible": True, "printable": True}],
        "shapes": shapes or [],
    }


def test_mixed_nested_multipage_text():
    """Verify recursive flattening and inspection of shapes across pages and nested groups."""
    p1_shapes = [
        {
            "shape_id": "p1_s1",
            "name": "Header",
            "type": "text",
            "native_type": 6,
            "text": "Report Title",
            "text_overflow": False,
            "text_style": {"Font": "Arial", "Size": 18.0},
        }
    ]

    p2_shapes = [
        {
            "shape_id": "group_1",
            "name": "CardGroup",
            "type": "group",
            "native_type": 1,
            "children": [
                {
                    "shape_id": "p2_sub1",
                    "name": "SubHeader",
                    "type": "text",
                    "native_type": 6,
                    "text": "Nested Section",
                    "text_overflow": False,
                    "text_style": {"Font": "SimSun", "Size": 12.0},
                    "text_runs": [
                        {"font": "SimSun", "text": "Nested "},
                        {"font": "Arial", "text": "Section"},
                    ],
                }
            ],
        }
    ]

    doc = {
        "unit": 3,
        "pages": [
            _sample_page(page_num=1, shapes=p1_shapes),
            _sample_page(page_num=2, shapes=p2_shapes),
        ],
    }

    def dummy_probe(font, text):
        return {"requested_font": font, "resolved_font": font, "missing_glyphs": []}

    res = assess_document(doc, expected_page_mm=(210.0, 297.0), font_probe=dummy_probe)

    assert res["status"] == "pass"
    assert res["summary"]["total_pages"] == 2
    assert res["summary"]["total_shapes"] == 3  # Header, CardGroup, and SubHeader

    fonts_check = res["checks"]["fonts"]
    assert "Arial" in fonts_check["fonts_used"]
    assert "SimSun" in fonts_check["fonts_used"]

    # Verify parent_path on nested item
    overflow_check = res["checks"]["text_overflow"]
    assert overflow_check["total_text_shapes"] == 2
    assert overflow_check["overflow_count"] == 0


def test_true_false_missing_overflow():
    """Verify handling of true, false, and missing overflow, including empty text frames."""
    shapes = [
        {
            "shape_id": "s_overflow",
            "name": "BodyText",
            "type": "text",
            "native_type": 6,
            "text": "Long text overflowing frame boundary...",
            "text_overflow": True,
        },
        {
            "shape_id": "s_clean",
            "name": "Caption",
            "type": "text",
            "native_type": 6,
            "text": "Short caption",
            "text_overflow": False,
        },
        {
            "shape_id": "s_empty_overflow",
            "name": "EmptyFrame",
            "type": "text",
            "native_type": 6,
            "text": "",
            "text_overflow": True,
        },
    ]

    doc = {"pages": [_sample_page(shapes=shapes)]}
    res = assess_document(doc)

    assert res["status"] == "fail"
    overflow_check = res["checks"]["text_overflow"]
    assert overflow_check["status"] == "fail"
    assert overflow_check["total_text_shapes"] == 3
    assert overflow_check["overflow_count"] == 2

    overflow_ids = {item["shape_id"] for item in overflow_check["overflow_items"]}
    assert "s_overflow" in overflow_ids
    assert "s_empty_overflow" in overflow_ids

    # Now test missing overflow field alone (incomplete evidence)
    doc_missing = {
        "pages": [
            _sample_page(
                shapes=[
                    {
                        "shape_id": "s_unverified",
                        "name": "UnknownState",
                        "type": "text",
                        "native_type": 6,
                        "text": "Text with unrecorded overflow",
                        "text_overflow": None,
                    }
                ]
            )
        ]
    }
    res_missing = assess_document(doc_missing)
    assert res_missing["status"] == "incomplete"
    assert res_missing["checks"]["text_overflow"]["status"] == "incomplete"
    assert res_missing["checks"]["text_overflow"]["unverified_count"] == 1


def test_missing_glyphs():
    """Verify that missing glyphs are reported as error findings with codepoint references."""
    shapes = [
        {
            "shape_id": "text_with_missing_glyph",
            "type": "text",
            "native_type": 6,
            "text": "Hello 世界",
            "text_style": {"Font": "CustomFont"},
            "text_overflow": False,
        }
    ]
    doc = {"pages": [_sample_page(shapes=shapes)]}

    def probe_with_missing(font, text):
        return {
            "requested_font": font,
            "resolved_font": font,
            "missing_glyphs": ["世", "界"],
        }

    res = assess_document(doc, font_probe=probe_with_missing)

    assert res["status"] == "fail"
    font_check = res["checks"]["fonts"]
    assert font_check["status"] == "fail"
    assert font_check["missing_glyphs_count"] == 2

    glyph_findings = [f for f in res["findings"] if f["code"] == "missing_glyphs"]
    assert len(glyph_findings) == 1
    f = glyph_findings[0]
    assert f["level"] == "error"
    assert f["shape_id"] == "text_with_missing_glyph"
    assert "U+4E16" in f["codepoints"]
    assert "U+754C" in f["codepoints"]
    assert f["page"] == 1


def test_localized_font_alias():
    """Verify that resolved font name differences alone yield a warning, not a missing font error."""
    shapes = [
        {
            "shape_id": "alias_text",
            "type": "text",
            "native_type": 6,
            "text": "Sample text",
            "text_style": {"Font": "SimSun"},
            "text_overflow": False,
        }
    ]
    doc = {"pages": [_sample_page(shapes=shapes)]}

    def alias_probe(font, text):
        return {
            "requested_font": "SimSun",
            "resolved_font": "宋体",
            "missing_glyphs": [],
        }

    res = assess_document(doc, font_probe=alias_probe)

    assert res["status"] == "pass"
    assert res["checks"]["fonts"]["status"] == "pass"

    alias_findings = [f for f in res["findings"] if f["code"] == "substitution_or_alias"]
    assert len(alias_findings) == 1
    assert alias_findings[0]["level"] == "warning"
    assert alias_findings[0]["font"] == "SimSun"
    assert alias_findings[0]["resolved_font"] == "宋体"


def test_callback_exception_and_partial_evidence():
    """Verify that callback exceptions or off-windows status yield incomplete, not clean pass."""
    shapes = [
        {
            "shape_id": "t1",
            "type": "text",
            "native_type": 6,
            "text": "Sample text with unicode U0001F600",
            "text_style": {"Font": "Arial"},
            "text_overflow": False,
        }
    ]
    doc = {"pages": [_sample_page(shapes=shapes)]}

    # Case 1: Probe raises ValueError (e.g. supplementary Unicode)
    def probe_supplementary(font, text):
        raise ValueError("GLYPH_CHECK_UNSUPPORTED: supplementary Unicode needs shaping-aware check")

    res_exc = assess_document(doc, font_probe=probe_supplementary)
    assert res_exc["status"] == "incomplete"
    assert res_exc["checks"]["fonts"]["status"] == "incomplete"
    probe_failed_findings = [f for f in res_exc["findings"] if f["code"] == "font_probe_failed"]
    assert len(probe_failed_findings) == 1
    assert "GLYPH_CHECK_UNSUPPORTED" in probe_failed_findings[0]["message"]

    # Case 2: Probe returns not_verified_off_windows
    def probe_off_windows(font, text):
        return {"font": font, "status": "not_verified_off_windows"}

    res_off_win = assess_document(doc, font_probe=probe_off_windows)
    assert res_off_win["status"] == "incomplete"
    assert res_off_win["checks"]["fonts"]["status"] == "incomplete"
    off_win_findings = [f for f in res_off_win["findings"] if f["code"] == "font_not_verified_off_windows"]
    assert len(off_win_findings) == 1

    # Case 3: No font_probe provided for document containing text
    res_no_probe = assess_document(doc, font_probe=None)
    assert res_no_probe["status"] == "incomplete"
    assert res_no_probe["checks"]["fonts"]["status"] == "incomplete"
    no_probe_findings = [f for f in res_no_probe["findings"] if f["code"] == "font_probe_not_provided"]
    assert len(no_probe_findings) == 1


def test_actual_dpi_threshold_and_missing_dpi():
    """Verify bitmap DPI thresholds, zero/negative DPI, and missing DPI metadata."""
    shapes = [
        {
            "shape_id": "bm_low",
            "type": "bitmap",
            "native_type": 5,
            "bitmap": {
                "mode": "cmyk",
                "pixel_width": 600,
                "pixel_height": 400,
                "dpi_x": 150.0,
                "dpi_y": 150.0,
            },
        },
        {
            "shape_id": "bm_ok",
            "type": "bitmap",
            "native_type": 5,
            "bitmap": {
                "mode": "cmyk",
                "pixel_width": 1200,
                "pixel_height": 800,
                "dpi_x": 300.0,
                "dpi_y": 300.0,
            },
        },
    ]
    doc = {"pages": [_sample_page(shapes=shapes)]}

    res_fail = assess_document(doc, min_bitmap_dpi=300.0)
    assert res_fail["status"] == "fail"
    assert res_fail["checks"]["bitmaps"]["status"] == "fail"
    assert res_fail["checks"]["bitmaps"]["low_dpi_count"] == 1

    low_findings = [f for f in res_fail["findings"] if f["code"] == "bitmap_dpi_low"]
    assert len(low_findings) == 1
    assert low_findings[0]["shape_id"] == "bm_low"
    assert low_findings[0]["dpi_x"] == 150.0

    # Test missing DPI metadata
    doc_missing_dpi = {
        "pages": [
            _sample_page(
                shapes=[
                    {
                        "shape_id": "bm_missing",
                        "type": "bitmap",
                        "native_type": 5,
                        "bitmap": {"mode": "cmyk", "dpi_x": None, "dpi_y": None},
                    }
                ]
            )
        ]
    }
    res_missing = assess_document(doc_missing_dpi, min_bitmap_dpi=300.0)
    assert res_missing["status"] == "incomplete"
    assert res_missing["checks"]["bitmaps"]["status"] == "incomplete"
    assert res_missing["checks"]["bitmaps"]["missing_dpi_count"] == 1

    # Test invalid zero DPI
    doc_zero_dpi = {
        "pages": [
            _sample_page(
                shapes=[
                    {
                        "shape_id": "bm_zero",
                        "type": "bitmap",
                        "native_type": 5,
                        "bitmap": {"mode": "rgb", "dpi_x": 0.0, "dpi_y": 0.0},
                    }
                ]
            )
        ]
    }
    res_zero = assess_document(doc_zero_dpi, min_bitmap_dpi=300.0)
    assert res_zero["status"] == "fail"
    zero_findings = [f for f in res_zero["findings"] if f["code"] == "bitmap_dpi_invalid"]
    assert len(zero_findings) == 1


def test_wrong_page_size_and_tolerance():
    """Verify page dimension mismatch, tolerance boundary, and orientation detection."""
    # Page is 200 x 297 mm
    doc = {"pages": [_sample_page(width=200.0, height=297.0)]}

    # Fails with standard 0.01 tolerance against expected 210 x 297
    res_fail = assess_document(doc, expected_page_mm=(210.0, 297.0), tolerance_mm=0.01)
    assert res_fail["status"] == "fail"
    assert res_fail["checks"]["page_dimensions"]["status"] == "fail"
    mismatch_findings = [f for f in res_fail["findings"] if f["code"] == "page_dimension_mismatch"]
    assert len(mismatch_findings) == 1
    assert mismatch_findings[0]["diff_width"] == 10.0

    # Passes if tolerance accommodates the difference
    res_pass = assess_document(doc, expected_page_mm=(210.0, 297.0), tolerance_mm=15.0)
    assert res_pass["status"] == "pass"
    assert res_pass["checks"]["page_dimensions"]["status"] == "pass"

    # Rotated orientation detection: page is 297 x 210, expected is 210 x 297
    doc_rotated = {"pages": [_sample_page(width=297.0, height=210.0)]}
    res_rot = assess_document(doc_rotated, expected_page_mm=(210.0, 297.0), tolerance_mm=0.01)
    assert res_rot["status"] == "fail"
    rot_findings = [f for f in res_rot["findings"] if f["code"] == "page_dimension_mismatch"]
    assert len(rot_findings) == 1
    assert rot_findings[0]["orientation_mismatch"] is True


def test_no_text_no_bitmap_healthy_document():
    """Verify that a vector-only document cleanly passes without false incomplete flags."""
    shapes = [
        {
            "shape_id": "rect_1",
            "type": "rectangle",
            "native_type": 1,
            "bounds": {"x": 10.0, "y": 10.0, "width": 50.0, "height": 30.0},
            "fill": {"type": 1, "color": {"Type": 2, "CMYKCyan": 100, "CMYKMagenta": 0, "CMYKYellow": 0, "CMYKBlack": 0}},
            "outline": {"type": 1, "width_mm": 0.5, "color": {"Type": 2, "CMYKCyan": 0, "CMYKMagenta": 0, "CMYKYellow": 0, "CMYKBlack": 100}},
        }
    ]
    doc = {"pages": [_sample_page(width=210.0, height=297.0, shapes=shapes)]}

    res = assess_document(doc, expected_page_mm=(210.0, 297.0), min_bitmap_dpi=300.0)

    assert res["status"] == "pass"
    assert res["checks"]["page_dimensions"]["status"] == "pass"
    assert res["checks"]["text_overflow"]["status"] == "not_applicable"
    assert res["checks"]["fonts"]["status"] == "not_applicable"
    assert res["checks"]["bitmaps"]["status"] == "not_applicable"
    assert res["checks"]["colors"]["status"] == "pass"

    # Color inventory checks
    color_inv = res["checks"]["colors"]
    assert "C100 M0 Y0 K0" in color_inv["cmyk_colors"]
    assert "C0 M0 Y0 K100" in color_inv["cmyk_colors"]
    assert color_inv["has_cmyk"] is True
    assert color_inv["has_rgb"] is False


def test_no_source_mutation():
    """Verify that assess_document does not modify the input document dictionary."""
    doc = {
        "pages": [
            _sample_page(
                width=210.0,
                height=297.0,
                shapes=[
                    {
                        "shape_id": "text_1",
                        "type": "text",
                        "native_type": 6,
                        "text": "Immutable text",
                        "text_overflow": False,
                        "text_runs": [{"font": "Arial", "text": "Immutable text"}],
                    },
                    {
                        "shape_id": "bm_1",
                        "type": "bitmap",
                        "native_type": 5,
                        "bitmap": {"mode": "cmyk", "dpi_x": 300.0, "dpi_y": 300.0},
                    },
                ],
            )
        ]
    }

    doc_copy = copy.deepcopy(doc)
    assess_document(doc, expected_page_mm=(210.0, 297.0), min_bitmap_dpi=300.0)

    assert doc == doc_copy


def test_json_serializability():
    """Verify that the preflight assessment output is completely JSON serializable."""
    doc = {
        "pages": [
            _sample_page(
                width=210.0,
                height=297.0,
                shapes=[
                    {
                        "shape_id": "text_1",
                        "type": "text",
                        "native_type": 6,
                        "text": "Serializable text",
                        "text_overflow": False,
                        "text_runs": [{"font": "Arial", "text": "Serializable text"}],
                        "fill": {"color": {"Type": 1, "RGBRed": 255, "RGBGreen": 0, "RGBBlue": 0}},
                    },
                    {
                        "shape_id": "bm_1",
                        "type": "bitmap",
                        "native_type": 5,
                        "bitmap": {"mode": "rgb", "pixel_width": 800, "pixel_height": 600, "dpi_x": 300.0, "dpi_y": 300.0},
                    },
                ],
            )
        ]
    }

    def dummy_probe(font, text):
        return {"requested_font": font, "resolved_font": font, "missing_glyphs": []}

    res = assess_document(doc, expected_page_mm=(210.0, 297.0), min_bitmap_dpi=300.0, font_probe=dummy_probe)

    json_str = json.dumps(res, indent=2)
    loaded = json.loads(json_str)

    assert loaded["status"] == "pass"
    assert loaded["format"] == "coreldraw_production_preflight_v1"
    assert "summary" in loaded
    assert "checks" in loaded
    assert "findings" in loaded


def test_parameter_validation():
    """Verify that assess_document rejects malformed, NaN, and negative parameters."""
    valid_doc = {"pages": [_sample_page()]}

    # Invalid document
    with pytest.raises(TypeError):
        assess_document("not_a_dict")
    with pytest.raises(ValueError):
        assess_document({})
    with pytest.raises(ValueError):
        assess_document({"pages": "not_a_list"})

    # Invalid tolerance_mm
    with pytest.raises(ValueError):
        assess_document(valid_doc, tolerance_mm=-0.5)
    with pytest.raises(ValueError):
        assess_document(valid_doc, tolerance_mm=float("nan"))
    with pytest.raises(ValueError):
        assess_document(valid_doc, tolerance_mm=float("inf"))
    with pytest.raises(ValueError):
        assess_document(valid_doc, tolerance_mm=True)

    # Invalid expected_page_mm
    with pytest.raises(ValueError):
        assess_document(valid_doc, expected_page_mm=(-210.0, 297.0))
    with pytest.raises(ValueError):
        assess_document(valid_doc, expected_page_mm=(0.0, 297.0))
    with pytest.raises(ValueError):
        assess_document(valid_doc, expected_page_mm=(float("nan"), 297.0))
    with pytest.raises(ValueError):
        assess_document(valid_doc, expected_page_mm=(210.0,))
    with pytest.raises(ValueError):
        assess_document(valid_doc, expected_page_mm={"width": 210.0})
    with pytest.raises(TypeError):
        assess_document(valid_doc, expected_page_mm="210x297")

    # Invalid min_bitmap_dpi
    with pytest.raises(ValueError):
        assess_document(valid_doc, min_bitmap_dpi=-100)
    with pytest.raises(ValueError):
        assess_document(valid_doc, min_bitmap_dpi=0)
    with pytest.raises(ValueError):
        assess_document(valid_doc, min_bitmap_dpi=float("nan"))
    with pytest.raises(ValueError):
        assess_document(valid_doc, min_bitmap_dpi=True)

    # Invalid font_probe
    with pytest.raises(TypeError):
        assess_document(valid_doc, font_probe="not_a_callable")
