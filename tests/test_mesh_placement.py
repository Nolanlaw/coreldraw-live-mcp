"""Placement must cover affine changes omitted by isolated Mesh resources."""
from copy import deepcopy
import math
import pytest
from core.mesh_placement import mesh_placement,verify_mesh_intrinsic_placement


@pytest.fixture
def rectangular_mesh():
    def line(a,b):
        return {'points_native':[a,[(2*a[i]+b[i])/3 for i in (0,1)],[(a[i]+2*b[i])/3 for i in (0,1)],b]}
    return {'splines':{'rows':[line([0,0],[600000,0]),line([0,400000],[600000,400000])],
                       'columns':[line([0,0],[0,400000]),line([600000,0],[600000,400000])]}}


def test_identity_placement_uses_real_page_center_and_native_local_frame(rectangular_mesh):
    value=mesh_placement(rectangular_mesh,[1,0,0,1,-500100,-300287],[60,70],[60,70])
    assert value['basis_page_mm']==[[30,90],[90,90],[30,50]]
    assert value['basis_local_mm']==[[0,0],[60,0],[0,40]]
    # Corel's internal origin is unrelated to the public page origin.
    assert mesh_placement(rectangular_mesh,[1,0,0,1,1e6,-2e6],[60,70],[60,70])==value


def test_reflection_and_skew_are_visible_even_with_unchanged_resource(rectangular_mesh):
    original=deepcopy(rectangular_mesh)
    flip=mesh_placement(rectangular_mesh,[-1,0,0,1,99900,-300287],[60,70],[60,70])
    assert flip['basis_page_mm']==[[90,90],[30,90],[90,50]]
    shear=mesh_placement(rectangular_mesh,[1,-math.tan(math.radians(12)),0,1,0,0],[64.25115,70],[64.25115,70])
    assert shear['basis_page_mm'][1][0]-shear['basis_page_mm'][0][0]==60
    assert shear['basis_page_mm'][0][0]>shear['basis_page_mm'][2][0]
    assert rectangular_mesh==original


def test_scale_undo_float_noise_below_geometry_precision_is_stable(rectangular_mesh):
    baseline=mesh_placement(rectangular_mesh,[1,0,0,1,0,0],[60,70],[60,70])
    undo=mesh_placement(rectangular_mesh,[1.0000000149011612,0,0,1.0000000149011612,0,0],[60,70],[60,70])
    assert undo==baseline
    shifted=mesh_placement(rectangular_mesh,[1,0,0,1,0,0],[60.0001,70],[60.0001,70])
    assert shifted!=baseline


@pytest.mark.parametrize('matrix',[[0,0,0,0,0,0],[1,0,0,1,float('nan'),0],[1,2,3]])
def test_invalid_frame_is_rejected(rectangular_mesh,matrix):
    with pytest.raises(ValueError):mesh_placement(rectangular_mesh,matrix,[60,70],[60,70])


def test_intrinsic_boundary_edit_retains_affine_map_when_local_extents_change():
    old={'mesh_placement':{'basis_local_mm':[[0,0],[60,0],[0,40]],'basis_page_mm':[[30,90],[90,90],[30,50]]}}
    new={'mesh_placement':{'basis_local_mm':[[-2,0],[60,0],[-2,40]],'basis_page_mm':[[28,90],[90,90],[28,50]]}}
    verify_mesh_intrinsic_placement(old,new)
    new['mesh_placement']['basis_page_mm'][0][0]+=.001
    with pytest.raises(RuntimeError,match='affine placement'):
        verify_mesh_intrinsic_placement(old,new)
