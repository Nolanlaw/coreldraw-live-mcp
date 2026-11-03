"""Shared curve origin reconciliation must retain intrinsic geometry and native bounds."""
from copy import deepcopy
import pytest
from core.master_geometry import resolve_master_geometry,curve_bounds


def rectangle():
    return {'bounds':{'x':10,'y':5,'width':85,'height':10},'fill':{'type':1,'ink':'unchanged'},
        'display_curve':[{'closed':True,'nodes':[[14.9954,.0046],[99.9954,.0046],
            [99.9954,10.0046],[14.9954,10.0046]],
            'node_info':[{'index':i,'type':0} for i in range(1,5)],
            'segments':[{'type':0} for _ in range(4)]}]}


def test_actual_v21_wrong_page_origin_is_reconciled_without_changing_nodes_or_paint():
    value=rectangle();old=deepcopy(value)
    result=resolve_master_geometry(value)
    assert result['display_curve'][0]['nodes']==[[10,5],[95,5],[95,15],[10,15]]
    for key in ('closed','node_info','segments'):
        assert result['display_curve'][0][key]==old['display_curve'][0][key]
    assert result['bounds']==old['bounds'] and result['fill']==old['fill']


@pytest.mark.parametrize('field,value',[('width',84),('height',11)])
def test_mismatched_geometry_extent_is_rejected_instead_of_stretched_or_ignored(field,value):
    shape=rectangle();shape['bounds'][field]=value
    with pytest.raises(RuntimeError,match='extent'):resolve_master_geometry(shape)


def test_cubic_extrema_use_bezier_geometry_not_control_point_extents():
    shape={'bounds':{'x':3,'y':4,'width':10,'height':7.5},'curve':[
        {'closed':False,'nodes':[(20,-8),(30,-8)],'node_info':[{'index':1,'type':0},{'index':2,'type':0}],
         'segments':[{'type':1,'StartingControlPoint':(20,2),'EndingControlPoint':(30,2)}]}]}
    assert curve_bounds(shape['curve'])==(20,-8,30,-.5)
    resolve_master_geometry(shape)
    assert shape['curve'][0]['nodes']==[(3,4),(13,4)]
    assert shape['curve'][0]['segments'][0]['StartingControlPoint']==(3,14)
    assert curve_bounds(shape['curve'])==(3,4,13,11.5)


def test_complete_curve_is_required_and_closed_disconnected_subpaths_keep_their_relative_position():
    value=rectangle();other=deepcopy(value['display_curve'][0])
    other['nodes']=[[x+10,y+20] for x,y in other['nodes']]
    value['display_curve'].append(other);value['bounds'].update(width=95,height=30)
    resolve_master_geometry(value)
    assert value['display_curve'][1]['nodes'][0]==[20,25]
    value['display_curve']={'format':'opaque hash'}
    with pytest.raises(RuntimeError,match='complete native'):resolve_master_geometry(value)
