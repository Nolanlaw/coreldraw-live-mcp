"""Mesh affine proofs remain bound to the request after the command group."""
from copy import deepcopy
import pytest
from core.mesh_placement import mesh_affine_parameters
from core.verification import check_patch


@pytest.fixture
def edit():
    op={'op':'shape.set_bounds','target':'mesh','bounds':{'x':10,'y':20,'width':80,'height':30}}
    shape={'shape_id':'1','name':'mesh','type':'mesh_fill','native_type':20,'parent_path':[],
        'layer':'Layer 1','bounds':{'x':0,'y':0,'width':60,'height':40},'rotation_degrees':30,
        'mesh_placement':{'basis_page_mm':[[0,40],[60,40],[0,0]]},'mesh':{'resource':'intrinsic-unchanged'}}
    before={'canvas':{},'layers':[],'shapes':[shape]};after=deepcopy(before)
    after['shapes'][0].update(bounds=op['bounds'],rotation_degrees=23,
        mesh_placement={'basis_page_mm':[[10,50],[90,50],[10,20]]})
    receipt={'op':op['op'],'shape_id':'1','mesh_affine':{'parameters':mesh_affine_parameters(op)},
        'mesh_final_placement':after['shapes'][0]['mesh_placement'],'mesh_final_angle':23}
    return before,after,op,receipt


def test_mesh_derived_angle_requires_verified_affine_request(edit):
    before,after,op,receipt=edit
    check_patch(before,after,[op],[receipt])
    with pytest.raises(RuntimeError,match='requested parameters'):
        check_patch(before,after,[{**op,'bounds':{**op['bounds'],'width':90}}],[receipt])


def test_mesh_final_frame_and_angle_are_checked_independently(edit):
    before,after,op,receipt=edit
    after['shapes'][0]['mesh_placement']={'basis_page_mm':[[11,50],[91,50],[11,20]]}
    with pytest.raises(RuntimeError,match='Mesh placement changed'):
        check_patch(before,after,[op],[receipt])
    after['shapes'][0]['mesh_placement']=receipt['mesh_final_placement']
    after['shapes'][0]['rotation_degrees']=24
    with pytest.raises(RuntimeError,match='Mesh angle changed'):
        check_patch(before,after,[op],[receipt])


def test_mesh_intrinsic_colors_and_controls_remain_protected(edit):
    before,after,op,receipt=edit
    after['shapes'][0]['mesh']={'resource':'unrequested-color-or-control-change'}
    with pytest.raises(RuntimeError,match='protected fields'):
        check_patch(before,after,[op],[receipt])
