from pathlib import Path

import pytest

from core.cdr_mesh import decode_mesh_section
from core.cdr_mesh_edit import encode_mesh_section


MESH = Path(__file__).parent / "fixtures" / "mesh"


@pytest.mark.parametrize("value", [float("nan"), float("inf"), -float("inf"), 0.5, True, 2**31, -2**31 - 1])
@pytest.mark.parametrize("field", ["points_native", "native_index_pairs"])
def test_invalid_native_coordinates_identify_spline_and_point(field, value):
    mesh = decode_mesh_section((MESH / "baseline.bin").read_bytes())
    for axis in ("rows", "columns"):
        mesh["splines"][axis][0][field][0][0] = value
    with pytest.raises(ValueError, match=rf"spline 0 {field}\[0\].*int32"):
        encode_mesh_section(mesh)
