"""The final native batch signature must survive EndGroup and bind its request."""
from copy import deepcopy
import pytest
from core.node_topology import corner_parameters
from core.verification import check_patch


@pytest.fixture
def edit():
    op={'op':'curve.node_fillet','target':'edge','node_index':2,'radius_mm':3}
    shape={'shape_id':'1','name':'edge','type':'curve','native_type':3,'parent_path':[],
           'layer':'Layer 1','bounds':{'x':0,'y':0,'width':50,'height':50},'curve':['before'],'node_count':3}
    before={'canvas':{},'layers':[],'shapes':[shape]}
    after=deepcopy(before)
    after['shapes'][0].update(curve=['after'],node_count=4)
    receipt={'op':op['op'],'shape_id':'1','corner_request':corner_parameters(op),'corner_final_curve':['after']}
    return before,after,op,receipt


def test_corner_postflight_requires_the_actual_final_geometry(edit):
    before,after,op,receipt=edit
    check_patch(before,after,[op],[receipt])
    after['shapes'][0]['curve']=['after-EndGroup-drift']
    with pytest.raises(RuntimeError,match='corner geometry changed'):
        check_patch(before,after,[op],[receipt])


def test_corner_postflight_binds_measured_request_and_rejects_missing_proof(edit):
    before,after,op,receipt=edit
    with pytest.raises(RuntimeError,match='requested parameters'):
        check_patch(before,after,[{**op,'radius_mm':4}],[receipt])
    del receipt['corner_final_curve']
    with pytest.raises(RuntimeError,match='geometry is missing'):
        check_patch(before,after,[op],[receipt])


def test_corner_then_move_uses_final_batch_signature(edit):
    before,after,op,receipt=edit
    after['shapes'][0]['curve']=['corner-and-move']
    after['shapes'][0]['bounds']['x']=5
    receipt['corner_final_curve']=['corner-and-move']
    move={'op':'shape.move','target':'edge','x':5,'y':0}
    check_patch(before,after,[op,move],[receipt,{'op':move['op'],'shape_id':'1'}])
