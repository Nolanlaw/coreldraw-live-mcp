"""Native v21 gold through the actual topology verifier, including cyclic starts."""
from copy import deepcopy
import json
from pathlib import Path
import pytest
from core.node_topology import verify_node_topology
from core.curved_corner_verification import verify_curved_corner


def cases():
    return json.loads((Path(__file__).parent/'fixtures/node-topology/native-curved-corners.json').read_text(encoding='utf8'))['cases']


@pytest.mark.parametrize('number',range(10))
def test_curved_corner_gold_runs_through_actual_topology_verifier(number):
    value=cases()[number]
    result=verify_node_topology([value['old_subpath']],[value['new_subpath']],value['operation'])
    assert result['op']==value['operation']['op']
    assert result['after_node_count']==len(value['new_subpath']['nodes'])


def test_corner_does_not_authorize_an_unselected_subpath_change():
    value=cases()[0]
    sentinel={'closed':False,'nodes':[[0,0],[10,0]],'node_info':[{'index':1,'type':0},{'index':2,'type':0}],'segments':[{'type':0}]}
    other=deepcopy(sentinel)
    other['nodes'][1][1]=0.1
    with pytest.raises(RuntimeError,match='PRESERVATION_FAILED'):
        verify_node_topology([value['old_subpath'],sentinel],[value['new_subpath'],other],value['operation'])


@pytest.mark.parametrize('number',[0,2,3,4,7])
def test_trim_control_and_requested_measurements_are_independently_checked(number):
    value=deepcopy(cases()[number])
    for segment in value['new_subpath']['segments']:
        if segment['type']==1:
            segment['StartingControlPoint'][0]+=0.1
            break
    with pytest.raises(RuntimeError):
        verify_node_topology([value['old_subpath']],[value['new_subpath']],value['operation'])


def test_closed_first_multi_span_uses_incoming_trim_before_all_connector_nodes():
    value=deepcopy(cases()[2])
    old,new=value['old_subpath'],value['new_subpath']
    # Close the unchanged end-to-start leg, then choose the corner as start.
    for sub in (old,new):
        sub['closed']=True
        sub['segments'].append({'type':0})
    for sub,shift in ((old,1),(new,3)):
        for key in ('nodes','segments','node_info'):
            sub[key]=sub[key][shift:]+sub[key][:shift]
    result=verify_curved_corner(old,new,0,value['operation'])
    assert result['connector_segment_count']==2


def test_unmodified_neighbor_node_type_is_protected():
    value=deepcopy(cases()[0])
    value['new_subpath']['node_info'][0]['type']=2
    with pytest.raises(RuntimeError,match='PRESERVATION_FAILED'):
        verify_curved_corner(value['old_subpath'],value['new_subpath'],1,value['operation'])


def test_chamfer_trim_cannot_extend_the_source_leg():
    old={'closed':False,'nodes':[[0,50],[50,50],[50,100]],'segments':[{'type':0},{'type':0}]}
    new={'closed':False,'nodes':[[0,50],[-10,50],[50,65],[50,100]],'segments':[{'type':0},{'type':0},{'type':0}]}
    with pytest.raises(RuntimeError):
        verify_curved_corner(old,new,1,{'op':'curve.node_chamfer','distance_a_mm':60,'distance_b_mm':15})
