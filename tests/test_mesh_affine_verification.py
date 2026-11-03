"""Actual native placement gold plus wrong-angle and hidden-reflection checks."""
from copy import deepcopy
import json
from pathlib import Path
import pytest
from core.mesh_placement import verify_mesh_affine


def cases():return json.loads((Path(__file__).parent/'fixtures/mesh/native-affine.json').read_text(encoding='utf8'))['cases']


@pytest.mark.parametrize('number',range(6))
def test_actual_native_mesh_affine_parameters(number):
    c=cases()[number]
    proof=verify_mesh_affine(c['before'],c['after'],c['operation'],3)
    assert proof['max_basis_error_mm']<=0.00011


def test_changed_rotation_request_cannot_reuse_the_same_native_result():
    c=cases()[2]
    with pytest.raises(RuntimeError,match='MESH_TRANSFORM_FAILED'):
        verify_mesh_affine(c['before'],c['after'],{**c['operation'],'angle_degrees':31},3)


def test_unchanged_outer_bounds_do_not_hide_an_unrequested_reflection():
    c=cases()[0]
    after=deepcopy(c['after'])
    p=after['mesh_placement']['basis_page_mm']
    p[0],p[1]=p[1],p[0]
    with pytest.raises(RuntimeError,match='MESH_TRANSFORM_FAILED'):
        verify_mesh_affine(c['before'],after,c['operation'],3)


def test_native_angle_must_match_its_measured_placement():
    c=deepcopy(cases()[1])
    c['after']['rotation_degrees']=20
    with pytest.raises(RuntimeError,match='angle'):
        verify_mesh_affine(c['before'],c['after'],c['operation'],3)
