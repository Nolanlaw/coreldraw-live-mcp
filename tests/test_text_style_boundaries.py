"""Native active-format groups must not hide dormant script or language changes."""
from copy import deepcopy
from types import SimpleNamespace as NS
import re
import pytest
from core.text_style_boundaries import complete_character_boundaries


def run(monkeypatch,text,styles,*,markers=None,length=None,cuts=None,languages=None,evaluate=None):
    from core import appearance
    monkeypatch.setattr(appearance,'resolved_native_style',deepcopy)
    seen=[]
    def characters(start,count):
        position=start-1;seen.append((position,count))
        row=NS(Font='Test font',Size=12,Bold=False,Italic=False,Underline=0,Strikethru=0,
            Position=0,HorizShift=0,VertShift=0,CharSpacing=0,CharSet=0,
            LanguageID=(languages or {}).get(position,1033),RangeKerning=0,CharAngle=0)
        row.ObjectStyle=NS(GetProperty=lambda name:styles[position])
        return row
    length=length if length is not None else len(text.encode('utf-16-le'))//2
    result=complete_character_boundaries(None,NS(Characters=characters),text,length,
        cuts if cuts is not None else {0,length},markers or {},evaluate)
    return result,seen


def style(rtl='Arial',fontdoc='0000000000000000'):
    return {'latin':{'font':'Test font','weight':'4096','fontdoc':fontdoc},'RTL':{'font':rtl}}


def test_middle_inactive_script_change_is_not_hidden_by_equal_first_and_last(monkeypatch):
    styles={0:style(),1:style('Other script font'),2:style()};original=deepcopy(styles)
    (cuts,values),seen=run(monkeypatch,'abc',styles)
    assert cuts=={0,1,2,3} and values[1]['RTL']['font']=='Other script font'
    assert seen==[(0,1),(1,1),(2,1)] and styles==original


def test_language_change_is_protected_even_with_equal_complete_font_styles(monkeypatch):
    (cuts,_),_=run(monkeypatch,'abc',{i:style() for i in range(3)},languages={1:2052})
    assert cuts=={0,1,2,3}


def test_marker_slot_and_supplementary_scalar_are_mapped_without_surrogate_sampling(monkeypatch):
    (cuts,_),seen=run(monkeypatch,'a😀',{0:style(),1:style(),2:style()},length=4,cuts={0,1,4},
        markers={0:{'kind':'drop_cap','text':'G'}})
    assert cuts=={0,1,4} and seen==[(0,1),(1,1),(2,2)]


def test_opaque_font_document_handles_do_not_create_false_format_boundaries(monkeypatch):
    (cuts,_),_=run(monkeypatch,'ab',{0:style(fontdoc='1234567890abcdef'),1:style(fontdoc='fedcba0987654321')})
    assert cuts=={0,2}


def test_unknown_font_document_values_remain_protected(monkeypatch):
    (cuts,_),_=run(monkeypatch,'ab',{0:style(fontdoc='real-resource-A'),1:style(fontdoc='real-resource-B')})
    assert cuts=={0,1,2}


def test_bullet_slot_has_no_character_style_interface(monkeypatch):
    styles={0:None,1:style()}
    (cuts,values),_=run(monkeypatch,'a',styles,length=2,cuts={0,1,2},markers={0:{'kind':'bullet','symbol':'l','font':'Wingdings'}})
    assert cuts=={0,1,2} and values[0] is None and values[1]['latin']['font']=='Test font'


def test_incomplete_or_scalar_splitting_native_ranges_are_rejected(monkeypatch):
    with pytest.raises(RuntimeError,match='TEXT_RUN_READBACK_FAILED'):
        run(monkeypatch,'😀',{0:style()},length=2,cuts={0,1,2})


def test_fixed_batch_keeps_each_native_index_and_language_attribute(monkeypatch):
    queries=[]
    def evaluate(query):
        queries.append(query)
        return [[int(start)-1,int(count),'Test font',12,False,False,0,0,0,0,0,0,0,
                 2052 if int(start)==2 else 1033,0,0]
                for count,start in re.findall(r'Item\((\d+),(\d+)\)',query)]
    (cuts,_),_=run(monkeypatch,'abc',{i:style() for i in range(3)},evaluate=evaluate)
    assert cuts=={0,1,2,3} and len(queries)==1


def test_wrong_batch_range_indices_fall_back_to_complete_native_properties(monkeypatch):
    def evaluate(query):return [[99,1,'Test font',12,False,False,0,0,0,0,0,0,0,2052,0,0]]*3
    (cuts,_),_=run(monkeypatch,'abc',{i:style() for i in range(3)},evaluate=evaluate)
    assert cuts=={0,3}


def test_legacy_and_current_reader_contexts_restore_after_nesting_and_failure(monkeypatch):
    from core import sessions
    from core.text_style_boundaries import native_text_readback,complete_styles_enabled
    def inspect(doc,*,reader_contract_version):
        if doc=='fail':raise RuntimeError('Owned read failure')
        return complete_styles_enabled()
    monkeypatch.setattr(sessions,'_semantic_document',inspect)
    assert complete_styles_enabled()
    assert not sessions.semantic_document(None,reader_contract_version=3)
    with native_text_readback(complete=False):
        assert sessions.semantic_document(None,reader_contract_version=4)
        assert not complete_styles_enabled()
        with pytest.raises(RuntimeError,match='Owned read failure'):sessions.semantic_document('fail',reader_contract_version=3)
        assert not complete_styles_enabled()
    assert complete_styles_enabled()


def test_font_summary_uses_all_verified_body_glyphs_but_preserves_mixed_and_legacy_values():
    from core.appearance import update_text_font_summary
    from core.text_style_boundaries import native_text_readback
    item={'text_style':{'Font':'','Size':12,'Bold':False}}
    runs=[{'Text':'矿','Font':'微软雅黑'},{'Text':'editable','Font':'微软雅黑'},
          {'Text':'','Font':'Wingdings','inline_marker':{'kind':'bullet'}}]
    update_text_font_summary(item,runs)
    assert item['text_style']=={'Font':'微软雅黑','Size':12,'Bold':False}
    item['text_style']['Font']=''
    update_text_font_summary(item,[*runs,{'Text':'X','Font':'Other font'}])
    assert item['text_style']['Font']==''
    with native_text_readback(complete=False):update_text_font_summary(item,runs)
    assert item['text_style']['Font']==''
