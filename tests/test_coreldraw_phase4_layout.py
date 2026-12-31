"""Physical page size, independent defaults and bounds for all smart designs."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
from core.design_system import get_paper_spec, get_palette
from tools.smart_layout import plan_design_layout


@pytest.mark.parametrize("kind,paper,size", [
    ("business_card", "business_card", (90, 54)),
    ("signage", "Signage_200x80", (200, 80)),
    ("flyer", "a5", (148, 210)),
    ("poster", "A4", (210, 297)),
    ("invoice", "A4", (210, 297)),
])
def test_physical_blocks_and_overflow(kind, paper, size):
    result = plan_design_layout(kind, paper, 1)
    assert result.success, result.error
    layout = result.data["layout"]
    assert (layout["page_width"], layout["page_height"]) == size
    blocks = layout["blocks"]
    assert ("table_header" in blocks) == (kind == "invoice")
    for box in blocks.values():
        if isinstance(box, dict):
            assert 0 <= box["x"] < box["x"] + box["w"] <= size[0]
            assert 0 <= box["top_y"] < box["top_y"] + box["h"] <= size[1]
    assert blocks["totals_box"]["top_y"] + blocks["totals_box"]["h"] <= size[1]
    failed = plan_design_layout(kind, paper, 200)
    assert not failed.success and failed.code == "LAYOUT_OVERFLOW"
    assert "exceeds" in failed.error


@pytest.mark.parametrize("getter,name,key", [
    (get_palette, "corporate_navy", "primary"),
    (get_paper_spec, "BUSINESS_CARD", "width"),
    (get_paper_spec, "unknown", "height"),
])
def test_design_defaults_are_isolated(getter, name, key):
    first = getter(name)
    original = first[key]
    try:
        first[key] = None
        assert getter(name)[key] == original
    finally:
        first[key] = original


def test_zero_and_boundary_rows():
    assert plan_design_layout("invoice", "A4", 0).success
    assert plan_design_layout("invoice", "A4", 16).success
    assert plan_design_layout("invoice", "A4", 17).code == "LAYOUT_OVERFLOW"
    assert not plan_design_layout("flyer", "A5", -1).success
