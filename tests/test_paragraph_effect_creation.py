"""New effect frames retain the fonts set before native paragraph conversion."""
from copy import deepcopy
import json
from pathlib import Path
import pytest
from core.contracts import CreateText
from core.paragraph_effects import FONT_FIELDS,preflight_effect_creation,verify_created_paragraph_effects

CASES=json.loads((Path(__file__).parent/'fixtures/typography/native-v21-paragraph-effect-creation.json').read_text(encoding='utf8'))['cases']


def operation(case):
    effect={'kind':case['kind']}
    if case['kind']=='bullet':effect['baseline_shift_pt']=1  # Actual independent native golden input.
    return CreateText.model_validate({'op':'text.create_frame','text':case['text'],
        'bounds':{'x':15,'y':15,'width':145,'height':95},'paragraph_effects':[effect]}).model_dump(exclude_none=True)


def receipt(case):
    return {'created_paragraph_effects':{'font_runs_before_effects':[{k:r[k] for k in FONT_FIELDS if k in r} for r in case['before_font_runs']]}}


@pytest.mark.parametrize('case',CASES,ids=lambda c:c['kind'])
def test_native_creation_goldens_recover_the_exact_requested_text_fonts_and_effect(case):
    original=deepcopy(case)
    assert verify_created_paragraph_effects(case['shape'],operation(case),receipt(case))['editable_text_preserved']
    assert case==original


@pytest.mark.parametrize('damage',['body_font','marker','effect_parameter','body_text','missing_receipt'])
@pytest.mark.parametrize('case',CASES,ids=lambda c:c['kind'])
def test_created_effect_requires_complete_text_font_symbol_and_native_parameter_readback(case,damage):
    shape=deepcopy(case['shape']);proof=receipt(case)
    if damage=='body_font':shape['text_runs'][-1]['Font']='Different font'
    elif damage=='marker':shape['paragraph_markers'][0]['symbol' if case['kind']=='bullet' else 'text']='X'
    elif damage=='effect_parameter':shape['text_runs'][0]['BulletSize' if case['kind']=='bullet' else 'DropCapLinesDropped']+=1
    elif damage=='body_text':shape['text']='X'+shape['text']
    else:proof={}
    with pytest.raises(RuntimeError,match='PARAGRAPH_EFFECT_CREATION_FAILED'):
        verify_created_paragraph_effects(shape,operation(case),proof)


@pytest.mark.parametrize('extra',[{'op':'text.create_artistic'},
    {'text':' A','paragraph_effects':[{'kind':'drop_cap'}]},
    {'paragraph_effects':[{'kind':'bullet','paragraph_index':2}]},
    {'paragraph_effects':[{'kind':'bullet'},{'kind':'drop_cap'}]},
    {'paragraph_effects':[{'kind':'bullet','symbol_code':256}]}])
def test_invalid_effect_ranges_fonts_and_frame_types_fail_before_native_creation(extra):
    with pytest.raises(ValueError):
        CreateText.model_validate({'op':'text.create_frame','text':'A','bounds':{'x':0,'y':0,'width':40,'height':20},
            'paragraph_effects':[{'kind':'bullet'}],**extra})


def test_symbol_font_preflight_rejects_silent_font_substitution(monkeypatch):
    from core import fonts
    monkeypatch.setattr(fonts,'glyph_coverage',lambda *args:{'resolved_font':'Arial','missing_glyphs':[]})
    with pytest.raises(ValueError,match='BULLET_FONT_UNAVAILABLE'):
        preflight_effect_creation('A',[{'kind':'bullet','paragraph_index':1,'symbol_code':108}])
