"""Text/path relationships participate in the existing whole-page verifier."""
from copy import deepcopy
from types import SimpleNamespace
import pytest
from core.contracts import validate_batch
from core.effects import read_effects
from core.verification import check_patch,reopened_content
from test_operations import Collection


def fixture():
    path={'shape_id':'4','name':'path','native_type':3,'type':'curve','page':1,'layer':'Layer 1',
        'parent_path':[],'bounds':{'x':20,'y':40,'width':130,'height':0},'curve':[{'nodes':[[20,40],[150,40]]}]}
    text={'shape_id':'5','name':'text','native_type':6,'type':'text','page':1,'layer':'Layer 1',
        'parent_path':[],'bounds':{'x':25,'y':40,'width':41.4569,'height':4},
        'text':'沿路径 Text','text_native_type':0,
        'text_runs':[{'Start':0,'Length':8,'Text':'沿路径 Text','Font':'微软雅黑','Size':12,'Bold':False}],
        'text_style':{'Font':'微软雅黑','Size':12,'Bold':False},
        'native_styles':{'frame':{'columns':'auto,0','equalWidthColumns':'1','rtlColumns':'0'},
            'character':{'h_shift':'0','v_shift':'0','fill':{'primaryColor':'black'}}}}
    before={'canvas':{},'layers':[],'shapes':[path,text]}
    state={'shape_id':'5','is_on_path':True,'text_content':text['text'],'native_text_type':2,
        'text_shape_id':'5','path_shape_id':'4','effect_index':1,'shape_type':6,'text_type':'artistic',
        'distance_from_path_mm':0.0,'offset_mm':0.0,'orientation':'transform','orientation_native':4,
        'placement':'left','placement_native':0,'quadrant':None,'quadrant_native':None,
        'vert_placement':'baseline','vert_placement_native':1,'place_on_other_side':False}
    after=deepcopy(before);p,t=after['shapes'];t['text_native_type']=2;t['bounds']['x']=20
    t['native_styles']['frame']['columns']='414569,0'
    t['effects']=[{'index':1,'native_type':3,'modeled':True,'text_path':state}]
    p['effects']=[{'index':1,'native_type':4,'modeled':True,'text_path_controls':[
        {'index':1,'native_type':3,'text_shape_id':'5','path_shape_id':'4'}]}]
    receipt={'shape_id':'5','path_shape_id':'4','text_path_participant_ids':['5','4'],'native_text_type':2,
        'text_path_before':{'is_on_path':False,'text_content':text['text'],'native_text_type':0},
        'text_path_after':deepcopy(state)}
    return before,after,receipt


def test_fit_and_options_are_registered_in_the_real_batch_contract():
    ops=validate_batch([{'op':'text.fit_to_path','target':'text','path_shape_id':'path'},
        {'op':'text.path_options','target':'text','offset_mm':7},
        {'op':'text.detach_from_path','target':'text'}])
    assert [op['op'] for op in ops]==['text.fit_to_path','text.path_options','text.detach_from_path']


def test_fit_verifies_both_participants_and_preserves_native_glyph_styles():
    before,after,receipt=fixture()
    check_patch(before,after,[{'op':'text.fit_to_path','target':'5','path_shape_id':'4'}],[receipt])


def test_fitted_curve_may_split_runs_without_changing_a_single_glyph_style():
    before,after,receipt=fixture();whole=after['shapes'][1]['text_runs'][0]
    after['shapes'][1]['text_runs']=[{**whole,'Start':i,'Length':1,'Text':ch} for i,ch in enumerate(whole['Text'])]
    check_patch(before,after,[{'op':'text.fit_to_path','target':'5','path_shape_id':'4'}],[receipt])


@pytest.mark.parametrize('mutation',[
    lambda s:s['shapes'][0]['curve'][0]['nodes'][1].__setitem__(0,151),
    lambda s:s['shapes'][1]['text_runs'][0].__setitem__('Bold',True),
    lambda s:s['shapes'][1]['native_styles']['character'].__setitem__('v_shift','118'),
    lambda s:s['shapes'][1]['native_styles']['frame'].__setitem__('rtlColumns','1'),
    lambda s:s['shapes'][1].__setitem__('text','changed'),
    lambda s:s['shapes'][0]['effects'][0]['text_path_controls'][0].__setitem__('text_shape_id','999'),
    lambda s:s['shapes'][1]['effects'][0]['text_path'].__setitem__('path_shape_id','999'),
    lambda s:s['shapes'][1].__setitem__('text_native_type',1),
])
def test_fit_rejects_geometry_font_style_and_relationship_corruption(mutation):
    before,after,receipt=fixture();mutation(after)
    with pytest.raises(RuntimeError):
        check_patch(before,after,[{'op':'text.fit_to_path','target':'5','path_shape_id':'4'}],[receipt])


def test_path_option_change_cannot_mutate_an_unrequested_option():
    _,before,_=fixture();after=deepcopy(before)
    state=after['shapes'][1]['effects'][0]['text_path'];state['offset_mm']=7.0
    receipt={'shape_id':'5','path_shape_id':'4','text_path_participant_ids':['5','4'],'native_text_type':2,
        'text_path_before':deepcopy(before['shapes'][1]['effects'][0]['text_path']),'text_path_after':deepcopy(state)}
    op={'op':'text.path_options','target':'5','offset_mm':7}
    check_patch(before,after,[op],[receipt])
    state['orientation']='rotate';state['orientation_native']=0;receipt['text_path_after']=deepcopy(state)
    with pytest.raises(RuntimeError,match='unrequested path option'):
        check_patch(before,after,[op],[receipt])


def test_path_distance_can_materialize_custom_vertical_placement():
    _,before,_=fixture();after=deepcopy(before)
    state=after['shapes'][1]['effects'][0]['text_path']
    state.update(distance_from_path_mm=5.0,vert_placement='custom',vert_placement_native=0)
    receipt={'shape_id':'5','path_shape_id':'4','text_path_participant_ids':['5','4'],'native_text_type':2,
        'text_path_before':deepcopy(before['shapes'][1]['effects'][0]['text_path']),'text_path_after':deepcopy(state)}
    check_patch(before,after,[{'op':'text.path_options','target':'5','distance_from_path_mm':5}],[receipt])


def test_foreign_path_option_change_is_detected_even_without_moving_text():
    _,before,_=fixture();after=deepcopy(before)
    after['shapes'][1]['effects'][0]['text_path']['offset_mm']=7.0
    with pytest.raises(RuntimeError,match='PRESERVATION_FAILED'):
        check_patch(before,after,[{'op':'fill.remove','target':'4'}],[{'shape_id':'4'}])


def test_native_control_path_reader_protects_label_identity():
    path=SimpleNamespace(StaticID=4)
    top=SimpleNamespace(Text=SimpleNamespace(StaticID=5),Path=path)
    effect=SimpleNamespace(Type=4,ControlPath=SimpleNamespace(Effects=Collection([SimpleNamespace(Type=3,TextOnPath=top)])))
    path.Effects=Collection([effect])
    result=read_effects(path,SimpleNamespace(factor=1),lambda c:None)
    assert result[0]['modeled'] is True
    assert result[0]['text_path_controls'][0]['text_shape_id']=='5'
    top.Path=SimpleNamespace(StaticID=99)
    with pytest.raises(RuntimeError,match='control path identity'):
        read_effects(path,SimpleNamespace(factor=1),lambda c:None)


def test_unknown_control_path_effect_stays_explicitly_unmodeled():
    path=SimpleNamespace(StaticID=4,Effects=Collection([SimpleNamespace(Type=4,
        ControlPath=SimpleNamespace(Effects=Collection([SimpleNamespace(Type=99)])))]))
    result=read_effects(path,SimpleNamespace(factor=1),lambda c:None)
    assert result[0]['modeled'] is False
    assert result[0]['text_path_controls']==[{'index':1,'native_type':99}]


def test_reopen_rebinds_both_control_path_relationships():
    _,before,_=fixture()
    state={'origin':[0,0],'pages':[{'canvas':{'native_units_to_mm':1},'shapes':before['shapes']}]}
    actual=reopened_content(state)['pages'][0]['shapes']
    assert actual[0]['effects'][0]['text_path_controls'][0]['text_shape_id']=='object:1'
    assert actual[1]['effects'][0]['text_path']['path_shape_id']=='object:0'
