"""Local curve edits must prove more than a changed whole-curve hash."""
import sys
from copy import deepcopy
from pathlib import Path
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'server'))
from core.contracts import validate_batch


def test_explicit_nodes_and_native_arc_contracts():
    batch=validate_batch([
        {'op':'curve.node_move','target':'boundary','subpath_index':1,'node_index':2,'x':12,'y':15},
        {'op':'curve.node_set_type','target':'boundary','subpath_index':1,'node_index':2,'node_type':'smooth'},
        {'op':'shape.create_arc','ellipse_bounds':{'x':10,'y':20,'width':40,'height':30},'start_angle_degrees':0,'end_angle_degrees':90},
        {'op':'shape.create_pie','ellipse_bounds':{'x':10,'y':20,'width':40,'height':30},'start_angle_degrees':30,'end_angle_degrees':240}])
    assert len(batch)==4
    with pytest.raises(ValueError,match='node_index'):
        validate_batch([{'op':'curve.node_move','target':'boundary','subpath_index':1,'node_index':0,'x':12,'y':15}])
    with pytest.raises(ValueError,match='angle'):
        validate_batch([{'op':'shape.create_arc','ellipse_bounds':{'x':10,'y':20,'width':40,'height':30},'start_angle_degrees':0,'end_angle_degrees':360}])


def state():
    return [{'closed':False,'nodes':[(0,0),(10,0),(20,0),(30,0)],
        'node_info':[{'index':i+1,'type':0} for i in range(4)],
        'segments':[{'type':1,'StartingControlPoint':(i*10+2,0),'EndingControlPoint':(i*10+8,0)} for i in range(3)]}]


def test_local_node_move_keeps_other_nodes_and_nonadjacent_controls():
    from core.geometry import verify_node_edit
    before=state();after=deepcopy(before);after[0]['nodes'][1]=(12,15)
    after[0]['segments'][0]['EndingControlPoint']=(10,15)
    after[0]['segments'][1]['StartingControlPoint']=(14,15)
    op={'op':'curve.node_move','subpath_index':1,'node_index':2,'x':12,'y':15}
    proof=verify_node_edit(before,after,op)
    assert proof['protected_nodes_verified']==3
    assert proof['protected_segments_verified']==1
    changed=deepcopy(after);changed[0]['nodes'][3]=(31,0)
    with pytest.raises(RuntimeError,match='PRESERVATION_FAILED'):
        verify_node_edit(before,changed,op)
    changed=deepcopy(after);changed[0]['segments'][2]['EndingControlPoint']=(999,0)
    with pytest.raises(RuntimeError,match='PRESERVATION_FAILED'):
        verify_node_edit(before,changed,op)


def test_node_type_readback_rejects_noop_and_preserves_unselected_nodes():
    from core.geometry import verify_node_edit
    before=state();op={'op':'curve.node_set_type','subpath_index':1,'node_index':2,'node_type':'smooth'}
    with pytest.raises(RuntimeError,match='READBACK_FAILED'):
        verify_node_edit(before,before,op)
    after=deepcopy(before);after[0]['node_info'][1]['type']=1
    assert verify_node_edit(before,after,op)['node_type']==1
    after[0]['node_info'][3]['type']=1
    with pytest.raises(RuntimeError,match='PRESERVATION_FAILED'):
        verify_node_edit(before,after,op)


def test_arc_verification_uses_full_ellipse_frame_and_rejects_silent_full_ellipse():
    from core.geometry import verify_created_arc
    op=validate_batch([{'op':'shape.create_arc','ellipse_bounds':{'x':10,'y':20,'width':40,'height':30},
                       'start_angle_degrees':0,'end_angle_degrees':90}])[0]
    actual={'kind':'ellipse','type':1,'center_mm':{'x':30,'y':35},'radius_x_mm':20,'radius_y_mm':15,
            'start_angle_degrees':0,'end_angle_degrees':90,'clockwise':False}
    verify_created_arc(actual,op)
    for changed in ({'type':0},{'radius_x_mm':10},{'clockwise':True},{'center_mm':{'x':20,'y':35}}):
        with pytest.raises(RuntimeError,match='READBACK_FAILED'):
            verify_created_arc({**actual,**changed},op)
    verify_created_arc({**actual,'start_angle_degrees':90,'end_angle_degrees':0,'clockwise':False},
                       {**op,'clockwise':True})
