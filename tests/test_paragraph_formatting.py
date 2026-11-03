"""Complete intent is checked against real CorelDRAW v21 paragraph snapshots."""
from copy import deepcopy
import json
from pathlib import Path
from types import SimpleNamespace as NS
import pytest
from core.paragraph_formatting import ParagraphFormat,verify_paragraph_change,prepare_paragraph_change,paragraph_intervals,native_body_prefix


CASES=json.loads((Path(__file__).parent/'fixtures/typography/native-v21-paragraph-formatting.json').read_text(encoding='utf8'))['cases']


def operation(case):
    value={'op':'text.set_paragraph','target':'paragraph sample','paragraph_index':case['paragraph_index']}
    if case['mode']=='indents':value.update(first_line_indent_mm=2,left_indent_mm=5,right_indent_mm=3)
    elif case['mode']=='spacing':value['spacing_percent']={'line':125,'before':2,'after':3}
    elif case['mode']=='hyphenation':value['hyphenation']={'enabled':True,'hot_zone_mm':4.5,'min_chars_before':3,'min_chars_after':2,'min_word_length':6,'all_cap_words':False,'capitalized_words':True}
    elif case['mode']=='clear_tabs':value['tabs']=[]
    else:value['tabs']=[{'position_mm':20,'alignment':'left','leadered':True},{'position_mm':55,'alignment':'right','leadered':False}]
    return ParagraphFormat.model_validate(value).model_dump(exclude_none=True)


def plan(case):
    return {'shape_id':next(s['shape_id'] for s in case['before']['pages'][0]['shapes'] if s['name']=='paragraph sample')}


@pytest.mark.parametrize('case',CASES,ids=lambda c:str(c['paragraph_index'])+'-'+c['mode'])
def test_actual_native_paragraph_transitions_match_complete_intent(case):
    original=deepcopy(case)
    proof=verify_paragraph_change(None,case['before'],case['after'],operation(case),plan(case))
    assert proof['paragraph_format_verified'] and proof['other_content_unchanged'] and case==original


@pytest.mark.parametrize('damage',['protected_shape','other_paragraph_font','other_paragraph_tabs','requested_value','paragraph_fill','style_graph','target_bounds'])
def test_requested_paragraph_permissions_do_not_allow_other_native_changes(damage):
    case=next(c for c in CASES if c['mode']=='indents' and c['paragraph_index']==2)
    after=deepcopy(case['after']);target=next(s for s in after['pages'][0]['shapes'] if s['name']=='paragraph sample')
    if damage=='protected_shape':after['pages'][0]['shapes'][0]['bounds']['x']+=1
    elif damage=='other_paragraph_font':target['text_runs'][0]['Font']='Another Font'
    elif damage=='other_paragraph_tabs':target['text_runs'][0]['native_styles']['paragraph']['tabs']=''
    elif damage=='requested_value':target['text_runs'][-1]['LeftIndent']=8
    elif damage=='paragraph_fill':target['text_runs'][-1]['native_styles']['character']['fill']['primaryColor']='RGB,USER,255,0,0'
    elif damage=='style_graph':after['style_sheet']['styles'].append({'name':'unrequested'})
    else:target['bounds']['height']+=1
    with pytest.raises(RuntimeError,match='PARAGRAPH_INTENT_FAILED'):
        verify_paragraph_change(None,case['before'],after,operation(case),plan(case))


@pytest.mark.parametrize('data',[{}, {'tabs':[{'position_mm':20},{'position_mm':10}]},
    {'tabs':[{'position_mm':20},{'position_mm':20}]},{'tabs':[{'position_mm':0}]},
    {'hyphenation':{}},{'spacing_percent':{'line':125,'before':0}},{'paragraph_index':0,'tabs':[]},
    {'spacing_percent':{'line':-1,'before':0,'after':0}}])
def test_incomplete_or_ambiguous_paragraph_intent_fails_before_a_native_write(data):
    with pytest.raises(ValueError):ParagraphFormat.model_validate({'op':'text.set_paragraph','target':'text',**data})


def native_fixture():
    case=deepcopy(CASES[0]);row=next(s for s in case['before']['pages'][0]['shapes'] if s['name']=='paragraph sample')
    intervals=paragraph_intervals(row['text'])
    spans=[NS(Start=a,Length=b-a,Effect=0) for a,b in intervals]
    story=NS(Text=row['text'],Length=len(row['text'].encode('utf-16-le'))//2,
        Paragraphs=NS(Count=len(spans),Item=lambda number:spans[number-1]))
    shape=NS(Type=6,StaticID=row['shape_id'],Locked=False,Layer=NS(Editable=True),Text=NS(Type=1,Story=story))
    return case,row,shape,NS(ActivePage=NS(Index=1)),spans


def test_complete_paragraph_preflight_does_not_write_native_properties():
    case,row,shape,doc,spans=native_fixture();original=deepcopy(case)
    value=prepare_paragraph_change(doc,case['before'],operation(case),shape)
    assert value['shape_id']==row['shape_id'] and value['intervals']==[paragraph_intervals(row['text'])[0]]
    assert case==original and shape.Text.Story.Text==row['text'] and not shape.Locked


@pytest.mark.parametrize('case_name',['artistic','shape_locked','layer_locked','linked_frames','named_style','inline_marker','effect','changed_text','invalid_index'])
def test_unsupported_paragraph_state_is_rejected_before_native_writes(case_name):
    case,row,shape,doc,spans=native_fixture();op=operation(case)
    if case_name=='artistic':shape.Text.Type=0
    elif case_name=='shape_locked':shape.Locked=True
    elif case_name=='layer_locked':shape.Layer.Editable=False
    elif case_name=='linked_frames':row['text_flow']['chain_length']=2
    elif case_name=='named_style':row['style_links']=[{'name':'Linked paragraph'}]
    elif case_name=='inline_marker':shape.Text.Story.Length+=1
    elif case_name=='effect':spans[0].Effect=1
    elif case_name=='changed_text':shape.Text.Story.Text='X'+shape.Text.Story.Text[1:]
    else:op['paragraph_index']=100
    with pytest.raises(ValueError):prepare_paragraph_change(doc,case['before'],op,shape)


def test_native_paragraph_positions_include_each_synthetic_slot():
    markers=[{'start_utf16':0,'count_utf16':1,'kind':'drop_cap','text':'G'},
             {'start_utf16':8,'count_utf16':1,'kind':'bullet','symbol':'l','font':'Wingdings'}]
    assert paragraph_intervals('eology\rField',markers)==[(0,8),(8,14)]
    with pytest.raises(ValueError,match='paragraph boundary'):
        paragraph_intervals('eology\rField',[{**markers[0],'start_utf16':1}])


def test_native_visible_allocation_excludes_synthetic_characters_from_body_text():
    runs=[{'Start':0,'Length':1,'Text':'','inline_marker':{'kind':'drop_cap','text':'G'}},
          {'Start':1,'Length':7,'Text':'eology\r'},{'Start':8,'Length':5,'Text':'Field'}]
    assert native_body_prefix(runs,0)==''
    assert native_body_prefix(runs,8)=='eology\r'
    assert native_body_prefix(runs,10)=='eology\rFi'
    with pytest.raises(ValueError,match='exceeds'):native_body_prefix(runs,14)
    with pytest.raises(ValueError,match='Incomplete'):native_body_prefix([runs[1]],2)


@pytest.mark.parametrize('overflow,is_empty',[(True,True),(False,True),(True,False)])
def test_paragraph_reflow_with_no_native_visible_range_requires_real_empty_overflow(overflow,is_empty):
    case=deepcopy(next(c for c in CASES if c['mode']=='indents' and c['paragraph_index']==2))
    after=case['after'];target=next(s for s in after['pages'][0]['shapes'] if s['name']=='paragraph sample')
    target['text_flow'].update(frame_text='',frame_interval_utf16=None,overflow=overflow,is_empty=is_empty)
    target['text_overflow']=overflow
    if overflow and is_empty:
        assert verify_paragraph_change(None,case['before'],after,operation(case),plan(case))['paragraph_format_verified']
    else:
        with pytest.raises(RuntimeError,match='PARAGRAPH_INTENT_FAILED'):
            verify_paragraph_change(None,case['before'],after,operation(case),plan(case))


@pytest.mark.parametrize('value',[{}, {'lines':0},{'distance_mm':-1}])
def test_invalid_existing_drop_cap_parameters_fail_contract_validation(value):
    with pytest.raises(ValueError):ParagraphFormat.model_validate({'op':'text.set_paragraph','target':'text','drop_cap':value})


def test_drop_cap_parameter_edit_cannot_create_an_effect_on_an_ordinary_paragraph():
    case,row,shape,doc,_=native_fixture()
    op=ParagraphFormat.model_validate({'op':'text.set_paragraph','target':'paragraph sample','drop_cap':{'lines':2}}).model_dump(exclude_none=True)
    with pytest.raises(ValueError,match='require an existing drop cap'):
        prepare_paragraph_change(doc,case['before'],op,shape)
