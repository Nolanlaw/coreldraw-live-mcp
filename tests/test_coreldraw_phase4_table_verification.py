import pytest

from core import table_verification as tables
from test_coreldraw_phase2_domain_perf import _table


def test_surrogate_frame_boundary_is_a_preservation_failure():
    shapes = _table(1)
    flow = shapes["t1-1"]["text_flow"]
    assert flow["frame_text"] == "矿😀A"
    flow.update(frame_interval_utf16=dict(start=0, count=2), frame_text="矿")
    with pytest.raises(RuntimeError, match="PRESERVATION_FAILED: table allocated frame text"):
        tables._grid(shapes, "root")
    flow["frame_interval_utf16"]["count"] = 1
    tables._grid(shapes, "root")


@pytest.mark.parametrize("fault", ["missing", "missing_id", "identity", "bounds"])
def test_grid_origin_requires_a_valid_first_cell(fault):
    shapes = _table(2)
    cell = shapes["c1-1"]
    if fault == "missing":
        del shapes["c1-1"]
    elif fault == "missing_id":
        del shapes["root"]["table"]["cells"][0]["cell_shape_id"]
    elif fault == "identity":
        cell["shape_id"] = "c2-2"
    else:
        del cell["bounds"]["x"]
    with pytest.raises(RuntimeError, match="PRESERVATION_FAILED: table "):
        tables._grid(shapes, "root")
