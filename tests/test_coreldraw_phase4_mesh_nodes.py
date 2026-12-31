from pathlib import Path

import pytest

from core.cdr_mesh import decode_mesh_section
from core.mesh_nodes import edit_mesh_nodes


MESH = Path(__file__).parent / "fixtures" / "mesh"


@pytest.mark.parametrize("axis", ["x_local_mm", "y_local_mm"])
@pytest.mark.parametrize("value", [1e308, -1e308, 214748.3648, -214748.3649])
def test_coordinate_scaling_range(axis, value):
    mesh = decode_mesh_section((MESH / "baseline.bin").read_bytes())
    edit = dict(row=0, column=0, x_local_mm=0, y_local_mm=0)
    edit[axis] = value
    with pytest.raises(ValueError, match=rf"{axis}.*signed coordinates"):
        edit_mesh_nodes(mesh, [edit])
