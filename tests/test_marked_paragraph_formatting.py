"""Full native marker transactions are verified without omitting any glyph."""
from copy import deepcopy
import json
from pathlib import Path
import pytest
from core.paragraph_formatting import ParagraphFormat,verify_paragraph_change

CASES=json.loads((Path(__file__).parent/'fixtures/typography/native-v21-marked-paragraph-formatting.json').read_text(encoding='utf8'))['cases']
CASES+=json.loads((Path(__file__).parent/'fixtures/typography/native-v21-drop-cap-parameters.json').read_text(encoding='utf8'))['cases']


@pytest.mark.parametrize('case',CASES,ids=lambda case:case['kind'])
def test_actual_marked_native_paragraph_transitions_match_complete_intent(case):
    original=deepcopy(case)
    operation=ParagraphFormat.model_validate(case['operation']).model_dump(exclude_none=True)
    proof=verify_paragraph_change(None,case['before'],case['after'],operation,{'shape_id':case['shape_id']})
    assert proof['paragraph_format_verified'] and proof['other_content_unchanged'] and case==original


@pytest.mark.parametrize('damage',['marker','display_text','body_font','second_paragraph','visible_native_count','other_object'])
def test_marker_paragraph_permissions_keep_symbol_letter_body_allocation_and_other_objects_protected(damage):
    case=next(c for c in CASES if c['kind']=='drop_cap');after=deepcopy(case['after'])
    shape=next(s for s in after['pages'][0]['shapes'] if s['shape_id']==case['shape_id'])
    if damage=='marker':shape['text_runs'][0]['inline_marker']['text']='H'
    elif damage=='display_text':shape['display_text']='H'+shape['display_text'][1:]
    elif damage=='body_font':shape['text_runs'][1]['Font']='Different font'
    elif damage=='second_paragraph':shape['text_runs'][-1]['LeftIndent']+=1
    elif damage=='visible_native_count':shape['text_flow']['frame_interval_utf16']['count']-=1
    else:next(s for s in after['pages'][0]['shapes'] if s['name']=='protected rectangle')['bounds']['x']+=1
    with pytest.raises(RuntimeError,match='PARAGRAPH_INTENT_FAILED'):
        verify_paragraph_change(None,case['before'],after,ParagraphFormat.model_validate(case['operation']).model_dump(exclude_none=True),{'shape_id':case['shape_id']})
