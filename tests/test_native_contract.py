"""Regression cases from the installed SDK, rather than the old incorrect mocks."""
import sys
from copy import deepcopy
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
from core.operations import apply_operations_raw, inspect_document_raw
from test_operations import Document, Shape, Text
from core.verification import check_patch


def test_font_family_change_preserves_other_style_and_top_left(monkeypatch):
    doc=Document();shape=Shape(1,6,40,50,80,10);shape.Text=Text('North America (NA)')
    shape.Text.Story.Size=17.648;shape.Text.Story.Bold=True;shape.Text.Story.Italic=True
    doc.ActivePage.Shapes.values.append(shape)
    original=inspect_document_raw(doc)['shapes'][0]
    monkeypatch.setattr('core.fonts.glyph_coverage',lambda font,text:{'resolved_font':font,'missing_glyphs':[]})
    def native_side_effect(text,font):
        text.Story.Font=font;text.Story.Bold=False;text.Story.Italic=False;text.Story.Size=10
        shape.PositionX+=2;shape.SizeHeight=15
    monkeypatch.setattr('core.operations._set_text_font',native_side_effect)
    apply_operations_raw(doc,[{'op':'text.set_style','shape_id':'1','font_family':'Microsoft YaHei'}])
    after=inspect_document_raw(doc)['shapes'][0]
    assert after['text_style']['Bold'] is True
    assert after['text_style']['Italic'] is True
    assert after['text_style']['Size']==17.648
    assert after['bounds']['x']==original['bounds']['x']
    assert after['bounds']['y']==original['bounds']['y']


@pytest.mark.parametrize('damage',['bold','position'])
def test_font_edit_readback_rejects_collateral_format_or_movement(damage):
    doc=Document();shape=Shape(1,6,40,50,80,10);shape.Text=Text('label')
    shape.Text.Story.Bold=True;shape.Text.Story.Italic=False
    doc.ActivePage.Shapes.values.append(shape)
    before=inspect_document_raw(doc);after=deepcopy(before)
    if damage=='bold':after['shapes'][0]['text_style']['Bold']=False
    else:after['shapes'][0]['bounds']['x']+=2
    with pytest.raises(RuntimeError,match='READBACK_FAILED'):
        check_patch(before,after,[{'op':'text.set_style','shape_id':'1','font_family':'Arial'}],[{'shape_id':'1'}])


def test_sdk_text_and_curve_types_are_not_interchanged():
    doc = Document()
    text = Shape(1, 6, 10, 20, 30, 10)
    text.Text = Text("断层 F1 α")
    curve = Shape(2, 3, 0, 0, 10, 10)
    doc.ActivePage.Shapes.values.extend([text, curve])
    observed = inspect_document_raw(doc)["shapes"]
    assert observed[0]["type"] == "text"
    assert observed[0]["text"] == "断层 F1 α"
    assert observed[1]["type"] == "curve"


def test_page_edge_offset_is_used_for_creation():
    doc = Document()
    doc.ActivePage.LeftX = -50
    doc.ActivePage.TopY = 400
    apply_operations_raw(doc, [{"op": "shape.create_rectangle", "bounds": {
        "x": 10, "y": 20, "width": 30, "height": 40}}])
    shape = doc.ActivePage.Shapes.values[0]
    assert shape.PositionX == -40
    assert shape.PositionY == 340
    assert inspect_document_raw(doc)["shapes"][0]["bounds"]["y"] == 20


def test_whole_batch_is_checked_before_first_write():
    doc = Document()
    with pytest.raises(ValueError):
        apply_operations_raw(doc, [
            {"op": "shape.create_rectangle", "bounds": {"x": 1, "y": 2, "width": 3, "height": 4}},
            {"op": "unsupported_operation"},
        ])
    assert doc.ActivePage.Shapes.Count == 0


def test_unknown_type_retains_numeric_value():
    doc = Document()
    doc.ActivePage.Shapes.values.append(Shape(1, 913, 0, 0, 10, 10))
    observed = inspect_document_raw(doc)["shapes"][0]
    assert observed["type"] == "unknown"
    assert observed["native_type"] == 913


def test_invalid_explicit_font_fallback_rejects_whole_batch(monkeypatch):
    def coverage(font, text):
        return {"requested_font": font, "resolved_font": font,
                "missing_glyphs": ["₂"] if "₂" in text else []}
    monkeypatch.setattr("core.fonts.glyph_coverage", coverage)
    doc = Document()
    with pytest.raises(ValueError, match="FONT_FALLBACK_MISSING_GLYPHS"):
        apply_operations_raw(doc, [
            {"op": "shape.create_rectangle", "bounds": {"x": 1, "y": 2, "width": 3, "height": 4}},
            {"op": "text.create_artistic", "text": "H₂O", "font_family": "primary",
             "fallback_font_family": "missing-too", "bounds": {"x": 1, "y": 2, "width": 30, "height": 10}},
        ])
    assert doc.ActivePage.Shapes.Count == 0
