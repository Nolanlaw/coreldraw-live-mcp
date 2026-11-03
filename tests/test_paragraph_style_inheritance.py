"""A CJK run without local paragraph style must inherit its own paragraph."""
from types import SimpleNamespace as NS
import json
import pytest
from core import appearance


def owner(value):return NS(GetProperty=lambda name:value,GetPropertyAsString=lambda name:json.dumps(value))


def test_second_paragraph_cannot_borrow_the_first_paragraphs_indent_cache(monkeypatch):
    monkeypatch.setattr(appearance,'resolved_native_style',lambda style:dict(style))
    first={'firstLineIndent':'20000','restOfLinesIndent':'50000','rightMargin':'30000'}
    second={'firstLineIndent':'0','restOfLinesIndent':'0','rightMargin':'0'}
    shape=NS(Style=owner(first));ranges=[(0,4,NS(ObjectStyle=owner(first))),(4,8,NS(ObjectStyle=owner(second)))];cache={}
    a=appearance._paragraph_fallback_style(shape,NS(Start=0,Length=1),True,ranges,cache)
    b=appearance._paragraph_fallback_style(shape,NS(Start=5,Length=2),True,ranges,cache)
    assert a==first and b==second and set(cache)=={0,4}
    b['firstLineIndent']='mutated'
    assert appearance._paragraph_fallback_style(shape,NS(Start=6,Length=1),True,ranges,cache)==second


@pytest.mark.parametrize('start,length',[(3,2),(9,1)])
def test_unrepresented_or_crossing_native_ranges_fail_instead_of_guessing(start,length,monkeypatch):
    monkeypatch.setattr(appearance,'resolved_native_style',lambda style:dict(style))
    shape=NS(Style=owner({'firstLineIndent':'999'}));ranges=[(0,4,NS(ObjectStyle=owner({}))),(4,8,NS(ObjectStyle=owner({})))]
    with pytest.raises(RuntimeError,match='unique owning paragraph'):
        appearance._paragraph_fallback_style(shape,NS(Start=start,Length=length),True,ranges,{})


def test_missing_native_paragraph_style_is_not_replaced_with_another_paragraph(monkeypatch):
    shape=NS(Style=owner({'firstLineIndent':'999'}));ranges=[(4,8,NS(Start=4,Length=4,ObjectStyle=owner(None)))]
    with pytest.raises(RuntimeError,match='missing effective paragraph style'):
        appearance._paragraph_fallback_style(shape,NS(Start=4,Length=1),True,ranges,{})


@pytest.mark.parametrize('effect',[0,2])
def test_drop_cap_or_restored_first_letter_uses_its_own_body_paragraph_style(effect,monkeypatch):
    monkeypatch.setattr(appearance,'resolved_native_style',lambda style:dict(style))
    actual={'dropCapOn':'1','linesToDrop':'3','spacingFromText':'15000'}
    requested=[]
    def ranges():
        requested.append('native ranges')
        return [NS(Start=0,Length=8,Text='Foreign\r',ObjectStyle=owner({'dropCapOn':'0'})),
                NS(Start=9,Length=6,Text='eology',ObjectStyle=owner(actual))]
    paragraph=NS(Start=8,Length=7,Effect=effect,ObjectStyle=owner(None))
    shape=NS(Style=owner({'dropCapOn':'0'}),Text=NS(Story=NS(EnumRanges=ranges)))
    assert appearance._paragraph_fallback_style(shape,NS(Start=9,Length=2),True,[(8,15,paragraph)],{})==actual
    assert requested==['native ranges']


def test_drop_cap_without_an_addressable_body_does_not_borrow_another_style():
    paragraph=NS(Start=8,Length=1,Effect=2,ObjectStyle=owner(None))
    shape=NS(Style=owner({'dropCapOn':'0'}))
    with pytest.raises(RuntimeError,match='missing effective paragraph style on its native body'):
        appearance._paragraph_fallback_style(shape,NS(Start=8,Length=1),True,[(8,9,paragraph)],{})


def test_first_paragraph_can_inherit_its_native_root_after_drop_cap_removal(monkeypatch):
    monkeypatch.setattr(appearance,'resolved_native_style',lambda style:dict(style))
    actual={'dropCapOn':'0','firstLineIndent':'0'}
    paragraph=NS(Start=0,Length=7,Effect=0,ObjectStyle=owner(None))
    shape=NS(Style=owner(actual))
    assert appearance._paragraph_fallback_style(shape,NS(Start=0,Length=7),True,[(0,7,paragraph)],{})==actual
