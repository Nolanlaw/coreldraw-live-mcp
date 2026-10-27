import sys
from pathlib import Path
from types import SimpleNamespace
import xml.etree.ElementTree as ET
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'server'))
from core.svg_import import prepare_svg_language, normalize_corel_svg_export
from core.operations import _curve_signature


def test_language_switch_preserves_geometry_and_first_matching_child():
    source = b'<svg xmlns="http://www.w3.org/2000/svg"><path id="coast" d="M0 0L2 3"/><switch transform="translate(2)"><text systemLanguage="tr">Turk</text><text systemLanguage="en-GB,en">English</text><text>Fallback</text></switch></svg>'
    result, report = prepare_svg_language(source, 'en-US')
    tree = ET.fromstring(result)
    assert [x.text for x in tree.iter() if x.tag.endswith('text')] == ['English']
    assert next(x for x in tree.iter() if x.tag.endswith('path')).attrib == {'id':'coast', 'd':'M0 0L2 3'}
    assert next(x for x in tree.iter() if x.tag == '{http://www.w3.org/2000/svg}g').get('transform') == 'translate(2)'
    assert report['switches_resolved'] == 1


def test_valid_export_bytes_are_unchanged():
    source = b'<svg xmlns="http://www.w3.org/2000/svg"><text x="2">A</text></svg>'
    result, report = normalize_corel_svg_export(source)
    assert result == source and report['editor_metadata_tokens_removed'] == 0


def test_only_recognized_foreign_metadata_is_removed_from_export():
    source = b'<svg xmlns="http://www.w3.org/2000/svg" xmlns:s="http://sodipodi.sourceforge.net/DTD/sodipodi-0.dtd"><g><text x="2" y="3" style="font-size:12px">Alpha</text><s:linespacing="125%" s:role="line" COREL_TOKEN/><path d="M0 0L2 3"/></g></svg>'
    result, report = normalize_corel_svg_export(source)
    assert report['editor_metadata_tokens_removed'] == 1
    parsed = ET.fromstring(result)
    assert parsed.find('.//{http://www.w3.org/2000/svg}text').attrib == {'x':'2','y':'3','style':'font-size:12px'}
    assert b'<path d="M0 0L2 3"/>' in result and b'Alpha' in result


def test_unrecognized_broken_rendering_is_not_recovered():
    with pytest.raises(ValueError):
        normalize_corel_svg_export(b'<svg xmlns="http://www.w3.org/2000/svg"><path d="bad" COREL_TOKEN/></svg>')


def test_curve_signature_detects_controls_and_flags():
    class Curve:
        def __init__(self):
            self.element = SimpleNamespace(PositionX=4.0, PositionY=5.0, ElementType=2, NodeType=1, Flags=132)
        def GetCurveInfo(self):
            return [self.element]
    class Geometry:
        def public_point(self, x, y):
            return x, y
    curve = Curve()
    shape = SimpleNamespace(Curve=curve)
    original = _curve_signature(shape, Geometry())
    curve.element.PositionX += 0.1
    assert _curve_signature(shape, Geometry()) != original
    curve.element.PositionX -= 0.1
    curve.element.Flags ^= 1
    assert _curve_signature(shape, Geometry()) != original
