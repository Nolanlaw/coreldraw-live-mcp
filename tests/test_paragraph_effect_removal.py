"""Effect removal keeps native editable letters and unrelated content intact."""
from copy import deepcopy
import json
from pathlib import Path
import pytest
from core.paragraph_formatting import ParagraphFormat,verify_paragraph_change

CASES=json.loads((Path(__file__).parent/'fixtures/typography/native-v21-paragraph-effect-removal.json').read_text(encoding='utf8'))['cases']


@pytest.mark.parametrize('case',CASES,ids=lambda c:c['kind'])
def test_actual_effect_removal_has_complete_document_intent(case):
    original=deepcopy(case)
    op=ParagraphFormat.model_validate(case['operation']).model_dump(exclude_none=True)
    assert verify_paragraph_change(None,case['before'],case['after'],op,{'shape_id':case['shape_id']})['other_content_unchanged']
    assert case==original


@pytest.mark.parametrize('damage',['letter','font','paint','second_paragraph','frame','other_object','effect'])
def test_removed_effect_does_not_authorize_other_edits(damage):
    case=next(c for c in CASES if c['kind']=='clear_drop_cap');after=deepcopy(case['after'])
    shape=next(s for s in after['pages'][0]['shapes'] if s['shape_id']==case['shape_id'])
    if damage=='letter':shape['text_runs'][0]['Text']='X'+shape['text_runs'][0]['Text'][1:]
    elif damage=='font':shape['text_runs'][0]['Font']='Different font'
    elif damage=='paint':shape['text_runs'][0]['native_styles']['character']['fill']['primaryColor']='RGB255,USER,255,0,0,100,00000000-0000-0000-0000-000000000000'
    elif damage=='second_paragraph':shape['text_runs'][-1]['LeftIndent']+=1
    elif damage=='frame':shape['text_flow']['frame_properties']['column_widths_mm'][0]-=1
    elif damage=='other_object':next(s for s in after['pages'][0]['shapes'] if s['name']=='protected rectangle')['bounds']['x']+=1
    else:shape['text_runs'][0]['Effect']=2
    with pytest.raises(RuntimeError,match='PARAGRAPH_(?:EFFECT_REMOVAL|INTENT)_FAILED'):
        verify_paragraph_change(None,case['before'],after,case['operation'],{'shape_id':case['shape_id']})


@pytest.mark.parametrize('extra',[{'remove_effect':False},{'left_indent_mm':2},{'drop_cap':{'lines':2}}])
def test_removal_is_explicit_and_separate_from_other_paragraph_mutations(extra):
    with pytest.raises(ValueError):
        ParagraphFormat.model_validate({'op':'text.set_paragraph','target':'sample','remove_effect':True,**extra})
