"""Native v21 style transitions, including effective defaults and visible paints."""
from copy import deepcopy
import json
from pathlib import Path
from types import SimpleNamespace as NS
import pytest
from core import style_object_verification as styles
from core.contracts import validate_batch


def cases():
    return json.loads((Path(__file__).parent/'fixtures/styles/native-v21-object-transitions.json').read_text(encoding='utf8'))['cases']


def application():
    return NS(CreateRGBColor=lambda r,g,b:NS(Type=5,Name='unnamed color',RGBRed=r,RGBGreen=g,RGBBlue=b),
        CreateCMYKColor=lambda c,m,y,k:NS(Type=2,Name='黑' if k==100 else 'unnamed color',CMYKCyan=c,CMYKMagenta=m,CMYKYellow=y,CMYKBlack=k))


@pytest.mark.parametrize('case',cases(),ids=lambda c:c['label'])
def test_thirteen_actual_native_transitions_protect_complete_document_content(monkeypatch,case):
    original=deepcopy(case)
    monkeypatch.setattr(styles,'capture_style_objects',lambda doc,ids:deepcopy(case['after_objects']))
    result=styles.verify_style_change(NS(Application=application()),case['before'],case['after'],case['operation'],case['plan'])
    assert result['all_other_content_unchanged'] and case==original
    assert json.loads(json.dumps(validate_batch([case['operation']])[0]))==case['operation']


@pytest.mark.parametrize('change',['geometry','other_color','extra_object','native_width','wrong_link','requested_rgb','system_layer'])
def test_valid_library_write_cannot_hide_an_incorrect_or_unrequested_object_edit(monkeypatch,change):
    case=cases()[2];after=deepcopy(case['after']);proof=deepcopy(case['after_objects'])
    row=after['pages'][0]['shapes'][0]
    if change=='geometry':row['bounds']['x']+=1
    elif change=='other_color':row['fill']['color']['RGBGreen']+=1
    elif change=='extra_object':after['pages'][0]['shapes'].append({**row,'shape_id':'extra'})
    elif change=='native_width':proof['4']['effective']['outline']['width']='9999'
    elif change=='wrong_link':proof['5']['properties']['fill']={'inherits':'other style'}
    elif change=='requested_rgb':proof['5']['effective']['fill']['primaryColor']='RGB255,USER,1,2,3,100,00000000-0000-0000-0000-000000000000'
    else:after['pages'][0]['layers'][0]['printable']=not after['pages'][0]['layers'][0]['printable']
    monkeypatch.setattr(styles,'capture_style_objects',lambda doc,ids:proof)
    with pytest.raises(RuntimeError,match='STYLE_OBJECT'):
        styles.verify_style_change(NS(Application=application()),case['before'],after,case['operation'],case['plan'])


def test_style_operation_batches_require_one_complete_matching_preflight():
    from core.operations import prepare_operations
    from test_operations import Document
    doc=Document()
    with pytest.raises(ValueError,match='preflight'):
        prepare_operations(doc,[{'op':'color_style.create','name':'missing proof','value':[1,2,3]}])


def test_reference_on_an_unbound_page_requires_explicit_detachment_before_native_reads(monkeypatch):
    from test_named_styles import Style
    case=cases()[2];before=deepcopy(case['before'])
    second=deepcopy(before['pages'][0]);before['pages'][0]['shapes']=[];before['pages'].append(second)
    doc=NS(StyleSheet=NS(AllStyles=[Style('地层填充')],AllStyleSets=[],ObjectDefaults=[]))
    def unexpected(*args):raise AssertionError('native appearance read before rejection')
    monkeypatch.setattr(styles,'capture_style_objects',unexpected)
    with pytest.raises(ValueError,match='detach_references'):
        styles.prepare_style_change(doc,before,{'op':'style.delete','name':'地层填充','detach_references':False})


def test_hidden_unused_symbol_reference_is_included_in_the_deletion_proof(monkeypatch):
    from test_named_styles import Style
    case=cases()[2];before=deepcopy(case['before'])
    hidden=deepcopy(before['pages'][0]['shapes'][1]);hidden['shape_id']='definition:object:0'
    before['symbol_library']=[{'name':'unused symbol','definition_shapes':[hidden]}]
    before['pages'][0]['shapes']=[]
    doc=NS(StyleSheet=NS(AllStyles=[Style('地层填充')],AllStyleSets=[],ObjectDefaults=[]))
    with pytest.raises(ValueError,match='detach_references'):
        styles.prepare_style_change(doc,before,{'op':'style.delete','name':'地层填充','detach_references':False})


def test_referenced_style_inheritance_is_followed_transitively():
    definitions={'fill':{'primaryColor':'RGB255,USER,1,2,3,100,11111111-2222-3333-4444-555555555555'},
                 'legend':{'fill':{'inherits':'fill'}}}
    assert styles._depends({'inherits':'legend'},'fill',definitions)
    assert styles._linked_color({'inherits':'legend'},'11111111-2222-3333-4444-555555555555',definitions)
    assert not styles._depends({'inherits':'legend'},'other',definitions)


def test_linked_uniform_color_preserves_an_existing_fill_style_inheritance_edge():
    case=cases()[7];plan=deepcopy(case['plan']);plan['target']='5'
    old=plan['objects']['5'];before=deepcopy(old)
    wanted=styles._expected_object(old,case['operation'],plan,case['before']['style_sheet'],case['after']['style_sheet'],'5')
    assert wanted['properties']['fill']['inherits']=='地层着色'
    assert wanted['effective']['fill']['primaryColor'].endswith(',关联地层色')
    assert wanted['properties']['outline']==old['properties']['outline'] and old==before


def test_linked_uniform_color_preserves_explicit_latent_secondary_paint():
    case=cases()[7];plan=deepcopy(case['plan']);plan['target']='5'
    old=deepcopy(plan['objects']['5'])
    secondary='CMYK,USER,0,0,0,0,100,00000000-0000-0000-0000-000000000000'
    old['properties']['fill']={**old['effective']['fill'],'secondaryColor':secondary}
    wanted=styles._expected_object(old,case['operation'],plan,case['before']['style_sheet'],case['after']['style_sheet'],'5')
    assert wanted['properties']['fill']['secondaryColor']==secondary
    assert wanted['properties']['fill']['primaryColor'].endswith(',关联地层色')
