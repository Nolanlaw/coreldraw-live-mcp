"""Guard native dimension mappings, physical measurements and association reflow."""
from copy import deepcopy
import pytest
from core.contracts import validate_batch
from core.dimensions import (requested_style,verify_dimension_number,verify_dimension_graph,
    verify_dimension_requested,LINEAR_UNITS,LINEAR_STYLE_UNITS,label_format_signature)


def test_all_dimension_models_normalize_twice_without_losing_requested_false():
    ref={'shape_id':'source','port':'top_left'}
    for op in (
      dict(op='dimension.create_linear',point1=ref,point2={**ref,'port':'top_right'},text_x=10,text_y=20),
      dict(op='dimension.create_angular',center=ref,point1={**ref,'port':'top_right'},point2={**ref,'port':'bottom_left'},text_x=10,text_y=20),
      dict(op='dimension.set_options',shape_id='dim',dynamic_text=False,prefix='',text_centered=False)):
        once=validate_batch([op]);assert validate_batch(once)==once
    with pytest.raises(ValueError):validate_batch([dict(op='dimension.set_options',shape_id='dim')])
    with pytest.raises(ValueError):validate_batch([dict(op='dimension.set_options',shape_id='dim',text_x=2)])


def test_local_style_uses_real_v21_units_and_internal_distances_not_legacy_enums():
    assert LINEAR_UNITS['mm']==15 and LINEAR_STYLE_UNITS['mm']==3
    assert set(LINEAR_UNITS)==set(LINEAR_STYLE_UNITS)
    patch=requested_style({'units':'cm','placement':'below','overhang_mm':1.25,
        'precision':3,'dynamic_text':False,'gap_on_free_extension_visible':True},0)
    assert patch=={'units':15,'textPlacement':1,'overhang':12500,'useDefaultOverhang':0,
                  'precision':3,'dynamicText':0,'hideGapOnFreeExtension':0}
    assert requested_style({'units':'radians'},1)=={'angularUnits':2}
    with pytest.raises(ValueError):requested_style({'units':'radians'},0)
    with pytest.raises(ValueError):requested_style({'style':'decimal'},1)
    with pytest.raises(ValueError):requested_style({'clockwise':False},0)


def decimal_state(**kwargs):
    return {'kind':'linear','measured':{'length_mm':5000},'style':{
        'dynamicText':'1','textStyle':'0','units':'3','precision':'2','prefix':'L=','suffix':'!',**kwargs}}


def test_decimal_check_includes_world_measurement_and_does_not_accept_stale_label():
    # 50mm on the page at drawing scale100 is 5000mm, not50mm.
    state=decimal_state();verify_dimension_number(state,'L=5000.00 mm!',lambda n,u:n)
    with pytest.raises(RuntimeError,match='independently measured'):
        verify_dimension_number(state,'L=50.00 mm!',lambda n,u:n)
    with pytest.raises(RuntimeError,match='prefix'):
        verify_dimension_number(state,'5000.00 mm!',lambda n,u:n)


@pytest.mark.parametrize('unit,physical,display',[(15,4,500),(1,1,196.8503937),(19,8,.005)])
def test_number_check_converts_style_units_through_the_correct_physical_unit(unit,physical,display):
    state=decimal_state(units=str(unit));seen=[]
    def convert(n,u):seen.append((n,u));return display
    verify_dimension_number(state,'L='+f'{display:.2f}'.replace('.',',')+' units!',convert)
    assert seen==[(5000,physical)]


def graph_fixture():
    state={'kind':'linear','label_id':'label','world_scale':1,'outline':{},
        'style':{'precision':'2','units':'3'},'common':{'Precision':2},'specific':{'Units':15,'Type':0},
        'native_point_getters':{'point1':'Point1','point2':'Point2'},
        'points':{'point1':{'shape_id':'source','type':4,'reference_data':'bbox5','bbox_type':5,'position_mm':[10,40]},
                  'point2':{'shape_id':'source','type':4,'reference_data':'bbox7','bbox_type':7,'position_mm':[40,40]}}}
    label={'text':'30.00 mm','text_runs':[{'Text':'30.00 mm','Start':0,'Length':8,'Font':'Arial','Size':11}]}
    source={'bounds':{'x':10,'y':20,'width':30,'height':20},'rotation_degrees':0}
    after=deepcopy(state);after['points']['point2']['position_mm']=[60,40]
    label_after=deepcopy(label);label_after['text']='50.00 mm';label_after['text_runs'][0].update(Text='50.00 mm')
    current={'source':{**source,'bounds':{**source['bounds'],'width':50}}}
    return state,after,label,label_after,{'source':source},current


def test_associative_resize_retains_exact_reference_and_uniform_rich_formatting():
    old,new,lb,la,previous,current=graph_fixture()
    verify_dimension_graph(old,new,lb,la,previous=previous,current=current)


@pytest.mark.parametrize('drift',['source','port','position','style','outline','scale','kind','font','linear_type'])
def test_reflow_rejects_unrequested_dimension_or_label_drift(drift):
    old,new,lb,la,previous,current=graph_fixture()
    if drift=='source':new['points']['point1']['shape_id']='other'
    elif drift=='port':new['points']['point1']['bbox_type']=4
    elif drift=='position':new['points']['point2']['position_mm'][0]=65
    elif drift=='style':new['style']['units']='1'
    elif drift=='outline':new['outline']={'width':3}
    elif drift=='scale':new['world_scale']=100
    elif drift=='kind':new['kind']='angular'
    elif drift=='font':la['text_runs'][0]['Font']='Other'
    elif drift=='linear_type':new['specific']['Type']=1
    with pytest.raises(RuntimeError):verify_dimension_graph(old,new,lb,la,previous=previous,current=current)


def test_explicit_style_edit_allows_only_requested_keys_and_native_projection():
    old,new,lb,la,previous,current=graph_fixture()
    new['style']['precision']='3';new['common']['Precision']=3
    op={'op':'dimension.set_options','precision':3}
    verify_dimension_graph(old,new,lb,la,op,previous,current)
    new['style']['units']='15'
    with pytest.raises(RuntimeError,match='unrequested'):verify_dimension_graph(old,new,lb,la,op,previous,current)


def test_requested_dimension_source_ids_and_ports_are_checked_against_final_snapshot():
    old,new,lb,la,previous,current=graph_fixture()
    new['outline']={'Width':.2,'color':'RGB black'}
    op={'op':'dimension.create_linear','point1':{'port':'bottom_left'},'point2':{'port':'bottom_right'},'outline_width_mm':.2}
    receipt={'dimension_after':deepcopy(new),'dimension_sources':{'point1':'source','point2':'source'},'dimension_outline_color':'RGB black'}
    verify_dimension_requested(new,op,receipt)
    receipt['dimension_sources']['point1']='other'
    with pytest.raises(RuntimeError,match='source association'):verify_dimension_requested(new,op,receipt)


def test_null_dimension_display_curve_never_falls_back_to_invalid_shape_curve(monkeypatch):
    from types import SimpleNamespace as S
    import core.operations as operations
    from core.coordinates import PageGeometry
    class DimensionShape:
        Type=14
        DisplayCurve=None
        Dimension=S(TextShape=S(Text=S(Story=S(Text='30.00 mm'))))
        Page=S(Parent=S(Parent=S(Application=S(ConvertUnits=lambda n,a,b:n))))
        @property
        def Curve(self):raise AssertionError('Native dimension has no Shape.Curve')
    monkeypatch.setattr(operations,'read_dimension',lambda *args:{'kind':'linear'})
    monkeypatch.setattr(operations,'verify_dimension_number',lambda *args:None)
    state=operations._primitive_geometry(DimensionShape(),PageGeometry(0,148,1),False)
    assert state['display_curve'] is None and state['dimension']['display_curve_available'] is False


def test_label_comparison_preserves_actual_faces_and_ink_while_inactive_faces_resolve():
    row={'Text':'宽','Start':0,'Length':1,'Font':'微软雅黑','Size':9,'Bold':False,
         'native_styles':{'character':{'farEast':{'font':'微软雅黑','size':'31750','version':'6.31','technology':'4','weight':'64'},
          'latin':{'font':'Unused','charset':'134','size':'42333'},'fill':{'type':'1','primaryColor':'RGB red'}}}}
    after=deepcopy(row);after['Text']='长';after['native_styles']['character']['latin'].update(font='Other unused',charset='0',size='31750')
    assert label_format_signature([row])==label_format_signature([after])
    for change in ('used_version','actual_size','ink','decoration'):
        bad=deepcopy(after)
        if change=='used_version':bad['native_styles']['character']['farEast']['version']='Different font file'
        elif change=='actual_size':bad['Size']=12
        elif change=='ink':bad['native_styles']['character']['fill']['primaryColor']='RGB blue'
        else:bad['native_styles']['character']['farEast']['weight']='128'
        assert label_format_signature([row])!=label_format_signature([bad])


def test_fingerprint_rebinds_only_generated_dimension_part_ids_and_keeps_content_strict():
    from core.sessions import _state_fingerprint
    state={'pages':[{'shapes':[
        {'shape_id':'source','native_type':1,'parent_path':[]},
        {'shape_id':'root','native_type':14,'parent_path':[],
         'dimension':{'label_id':'label','points':{'point1':{'shape_id':'source'}}}},
        {'shape_id':'part','native_type':3,'parent_path':['root'],'curve':{'sha256':'original'}},
        {'shape_id':'label','native_type':6,'parent_path':[],'text':'30 mm'},
        {'shape_id':'group','native_type':7,'parent_path':[]},
        {'shape_id':'user-child','native_type':3,'parent_path':['group'],'curve':{'sha256':'other'}}]}]}
    after=deepcopy(state);after['pages'][0]['shapes'][2]['shape_id']='regenerated-part'
    assert _state_fingerprint(state)==_state_fingerprint(after)
    assert state['pages'][0]['shapes'][2]['shape_id']=='part'
    for index in (0,1,3,5):
        bad=deepcopy(after);bad['pages'][0]['shapes'][index]['shape_id']='changed-user-object'
        assert _state_fingerprint(state)!=_state_fingerprint(bad)
    bad=deepcopy(after);bad['pages'][0]['shapes'][2]['curve']['sha256']='changed-geometry'
    assert _state_fingerprint(state)!=_state_fingerprint(bad)


def restoration_fixture():
    return {'pages':[{'shapes':[
        {'shape_id':'source','native_type':1,'parent_path':[],'bounds':{'x':10.,'y':20.,'width':30.,'height':40.}},
        {'shape_id':'root','native_type':14,'parent_path':[],'bounds':{'x':10.,'y':20.,'width':30.,'height':40.},
         'dimension':{'label_id':'label','label_anchor_mm':[12.,24.],
                      'points':{'point1':{'shape_id':'source','position_mm':[10.,20.]}},'style':{'precision':'2'}}},
        {'shape_id':'part','native_type':3,'parent_path':['root'],'bounds':{'x':10.,'y':20.,'width':30.,'height':40.},
         'curve':[{'closed':False,'nodes':[(10.,20.),(30.,40.)],'node_info':[{'type':0},{'type':0}],
                   'segments':[{'type':1,'StartingControlPoint':(10.,25.),'EndingControlPoint':(30.,35.)}]}]},
        {'shape_id':'label','native_type':6,'parent_path':[],'bounds':{'x':10.,'y':20.,'width':5.,'height':3.},
         'text':'30 mm','text_style':{'Size':9}}]}]}


def test_native_dimension_undo_precision_checks_all_coordinates_without_relaxing_fingerprint():
    from core.sessions import _state_fingerprint
    from core.verification import dimension_restoration_differences
    before=restoration_fixture();after=deepcopy(before);shapes=after['pages'][0]['shapes']
    shapes[1]['dimension']['label_anchor_mm'][1]+=.0001
    shapes[2]['curve'][0]['nodes'][1]=(30.,40.0001)
    shapes[2]['curve'][0]['segments'][0]['EndingControlPoint']=(30.,35.0001)
    shapes[3]['bounds']['y']+=.0001
    assert not dimension_restoration_differences(before,after)
    assert _state_fingerprint(before)!=_state_fingerprint(after)
    assert before['pages'][0]['shapes'][1]['dimension']['label_anchor_mm'][1]==24.
    for drift in ('source','reference','label','font','style','large_node','type','node_count','digest'):
        bad=deepcopy(after);parts=bad['pages'][0]['shapes']
        if drift=='source':parts[0]['bounds']['y']+=.0001
        elif drift=='reference':parts[1]['dimension']['points']['point1']['position_mm'][0]+=.0001
        elif drift=='label':parts[3]['text']='31 mm'
        elif drift=='font':parts[3]['text_style']['Size']=12
        elif drift=='style':parts[1]['dimension']['style']['precision']='3'
        elif drift=='large_node':parts[2]['curve'][0]['nodes'][1]=(30.,40.0002)
        elif drift=='type':parts[2]['curve'][0]['segments'][0]['type']=0
        elif drift=='node_count':parts[2]['curve'][0]['nodes'].append((30.,40.))
        else:parts[2]['curve']={'sha256':'changed opaque geometry'}
        assert dimension_restoration_differences(before,bad),drift
