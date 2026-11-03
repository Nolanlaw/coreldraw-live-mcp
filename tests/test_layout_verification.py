"""Real two-size-page master layout; prove both shared changes and non-target protection."""
from copy import deepcopy
import json
from pathlib import Path
import pytest
from core.layout_verification import verify_other_pages,verify_master_projections,verify_page_layout


def state():
    return json.loads((Path(__file__).parent/'fixtures/layout/native-master-layout-v2.json').read_text(encoding='utf8'))['before']


def named(shapes,name):return next(s for s in shapes if s['name']==name)


def test_actual_native_layout_and_shared_projection_offsets_are_consistent():
    before=state();original=deepcopy(before)
    verify_other_pages(before,deepcopy(before),2,[])
    assert before==original
    assert before['pages'][1]['master_projection_offset_mm']==[4.9954,5.0046]


@pytest.mark.parametrize('change',['other_local','projection_only','wrong_origin','master_definition','master_missing'])
def test_rejects_other_page_content_and_unexplained_shared_projection_changes(change):
    before=state();after=deepcopy(before)
    if change=='other_local':named(after['pages'][0]['shapes'],'local-only')['bounds']['x']+=2
    elif change=='projection_only':named(after['pages'][0]['shapes'],'shared-banner')['bounds']['x']+=2
    elif change=='wrong_origin':after['pages'][1]['master_projection_offset_mm'][0]+=2
    elif change=='master_definition':after['master_page']['shapes'][0]['bounds']['x']+=2
    else:after['master_page']=None
    with pytest.raises(RuntimeError):verify_other_pages(before,after,2,[])


def test_genuine_global_paint_change_is_allowed_only_when_each_page_matches_the_definition():
    before=state();after=deepcopy(before)
    master=after['master_page']['shapes'][0]
    master['fill']['color']['RGBRed']=88
    for page in after['pages']:
        named(page['shapes'],'shared-banner')['fill']=deepcopy(master['fill'])
    verify_other_pages(before,after,2,[{'op':'fill.set_rgb','target':'10','value':[88,100,140]}])
    named(after['pages'][0]['shapes'],'shared-banner')['outline']['width_mm']+=1
    with pytest.raises(RuntimeError,match='projection'):
        verify_other_pages(before,after,2,[{'op':'fill.set_rgb','target':'10','value':[88,100,140]}])


def test_actual_page_translation_is_checked_for_new_master_identity_including_all_control_points():
    before=state();after=deepcopy(before)
    old=after['master_page']['shapes'][0]
    new=deepcopy(old);new['shape_id']='99';new['name']='new shared'
    after['master_page']['shapes'].append(new)
    for page in after['pages']:
        projected=deepcopy(named(page['shapes'],'shared-banner'))
        projected['shape_id']='99';projected['name']='new shared';page['shapes'].append(projected)
        page['master_shape_ids'].append('99')
    verify_other_pages(before,after,1,[])
    projected=named(after['pages'][1]['shapes'],'new shared')
    projected['display_curve'][0]['nodes'][1][0]+=1
    with pytest.raises(RuntimeError,match='projection'):verify_other_pages(before,after,1,[])


def test_creating_first_shared_object_establishes_native_projection_metadata():
    after=state();before=deepcopy(after)
    ids={s['shape_id'] for s in before['master_page']['shapes']}
    before['master_page']['shapes']=[]
    for page in before['pages']:
        page['shapes']=[s for s in page['shapes'] if s['shape_id'] not in ids]
        page['master_shape_ids']=[];page['master_projection_offset_mm']=None
    verify_other_pages(before,after,1,[])


@pytest.mark.parametrize('page_index',[0,1])
def test_projection_identity_metadata_must_match_complete_native_objects(page_index):
    before=state();after=deepcopy(before)
    after['pages'][page_index]['master_shape_ids']=[]
    with pytest.raises(RuntimeError,match='projection'):
        verify_other_pages(before,after,1,[])


def test_per_page_master_visibility_does_not_authorize_global_or_other_page_flags():
    before=state();after=deepcopy(before)
    named(after['pages'][1]['master_layers'],'Shared header')['visible']=False
    operation={'op':'layer.set_flags','scope':'page_master','layer':'Shared header','visible':False}
    verify_other_pages(before,after,2,[operation])
    named(after['pages'][0]['master_layers'],'Shared header')['visible']=False
    with pytest.raises(RuntimeError):verify_other_pages(before,after,2,[operation])


def test_explicit_global_flags_require_all_page_proxies_and_protect_unrequested_flags():
    before=state();after=deepcopy(before)
    named(after['master_page']['layers'],'Shared header')['visible']=False
    for page in after['pages']:named(page['master_layers'],'Shared header')['visible']=False
    operation={'op':'layer.set_flags','scope':'master','layer':'Shared header','visible':False}
    verify_other_pages(before,after,2,[operation])
    named(after['pages'][0]['master_layers'],'Shared header')['printable']=False
    with pytest.raises(RuntimeError):verify_other_pages(before,after,2,[operation])


def stacking_cases():
    return json.loads((Path(__file__).parent/'fixtures/layout/native-master-local-stack.json').read_text(encoding='utf8'))['cases']


@pytest.mark.parametrize('case',stacking_cases(),ids=lambda c:str(c['page'])+'-'+c['mode'])
def test_actual_per_page_master_local_stacking_preserves_the_other_page(case):
    verify_other_pages(case['before'],case['after'],case['page'],[case['operation']])
    verify_page_layout(case['before']['pages'][case['page']-1],case['after']['pages'][case['page']-1],[case['operation']])


def test_master_local_stacking_cannot_change_an_unrequested_page_or_system_layer():
    case=stacking_cases()[0];after=deepcopy(case['after'])
    after['pages'][1]['all_layers'][0]['printable']=not after['pages'][1]['all_layers'][0]['printable']
    with pytest.raises(RuntimeError):verify_other_pages(case['before'],after,1,[case['operation']])
    after=deepcopy(case['after']);after['pages'][0]['all_layers'][0]['name']='changed system layer'
    with pytest.raises(RuntimeError):verify_page_layout(case['before']['pages'][0],after['pages'][0],[case['operation']])


def test_layer_stack_cannot_conceal_an_unrequested_object_reorder():
    case=stacking_cases()[0];after=deepcopy(case['after']['pages'][0])
    after['shapes'].reverse()
    with pytest.raises(RuntimeError,match='object order'):
        verify_page_layout(case['before']['pages'][0],after,[case['operation']])
