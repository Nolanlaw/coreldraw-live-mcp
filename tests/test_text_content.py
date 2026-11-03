"""Regression coverage for Corel 2019's bounded, stale TextRange objects."""
import sys
import copy
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'server'))
from tools.text import _set_text_content, _set_text_size


class TextFixture:
    def __init__(self, value):
        self.value = value
        self.styles = [dict(Font='Arial', Size=10, Bold=(i % 2 == 0), Italic=False,
                            Underline=0, Strikethru=0, Position=0, VertShift=0, HorizShift=0)
                       for i in range(len(value))]

    @property
    def Story(self):
        # Corel's returned range stays bounded to its old end after growth.
        return StoryFixture(self, len(self.value))


class StoryFixture:
    def __init__(self, text, length):
        self.text, self.length = text, length

    @property
    def Text(self):
        return self.text.value[:self.length]

    @Text.setter
    def Text(self, value):
        style = self.text.styles[0] if self.text.styles else dict(Font='Arial', Size=10, Bold=False, Italic=False)
        self.text.value = value
        self.text.styles = [dict(style) for _ in value]

    def Characters(self, start, count):
        if start < 1 or start + count - 1 > self.length:
            raise IndexError('stale TextRange')
        return CharacterFixture(self.text, start - 1, count)


class CharacterFixture:
    def __init__(self, text, start, count):
        object.__setattr__(self, 'text', text)
        object.__setattr__(self, 'start', start)
        object.__setattr__(self, 'count', count)

    def __getattr__(self, name):
        if name == 'Text':
            return self.text.value[self.start:self.start+self.count]
        return self.text.styles[self.start][name]

    def __setattr__(self, name, value):
        if name == 'Text':
            style = self.text.styles[self.start]
            end = self.start + self.count
            self.text.value = self.text.value[:self.start] + value + self.text.value[end:]
            self.text.styles[self.start:end] = [dict(style) for _ in value]
        else:
            self.text.styles[self.start][name] = value


@pytest.mark.parametrize(('original', 'new'), [
    ('挂岭脚', '挂岭脚测试'),
    ('ABC', '前ABC'),
    ('ABCD', 'AB中CD'),
    ('ABCD', 'ACD'),
    ('ABCD', 'AB文字CD'),
    ('ABC', 'XYZ'),
])
def test_edits_use_current_story_range(original, new):
    text = TextFixture(original)
    _set_text_content(text, new)
    assert text.value == new


def test_existing_character_styles_survive_insertion():
    text = TextFixture('ABCD')
    text.styles[1].update(Position=1, VertShift=0.25, Strikethru=1)
    original = [dict(style) for style in text.styles]
    _set_text_content(text, 'AB中CD')
    assert [text.styles[i] for i in (0, 1, 3, 4)] == original


def test_word_replacement_restores_language_and_charset_of_unchanged_neighbors(monkeypatch):
    text=TextFixture('地层中AB')
    for index,style in enumerate(text.styles):
        style.update(Font='宋体' if index<3 else 'Arial',
                     LanguageID=2052 if index<3 else 1033,CharSet=134 if index<3 else 0)
    before=copy.deepcopy(text.styles)
    original_setter=CharacterFixture.__setattr__
    def native_word_reset(span,name,value):
        original_setter(span,name,value)
        if name=='Text':
            # Observed v21 resets unedited neighboring CJK characters to English;
            # their in-memory Font remains cached until native save/reopen.
            for index in (0,3):span.text.styles[index].update(LanguageID=1033,CharSet=0)
    monkeypatch.setattr(CharacterFixture,'__setattr__',native_word_reset)
    _set_text_content(text,'地层新中AB')
    assert [text.styles[i] for i in (0,1,3,4,5)]==before
    assert text.styles[2]==before[1]


def test_size_assignment_preserves_character_language_and_charset(monkeypatch):
    text=TextFixture('地层AB')
    for index,style in enumerate(text.styles):
        style.update(LanguageID=2052 if index<2 else 1033,CharSet=134 if index<2 else 0)
    before=copy.deepcopy(text.styles)
    def resize(story,size):
        for style in story.text.styles:style['Size']=size
        story.text.styles[0].update(LanguageID=1033,CharSet=0)
    monkeypatch.setattr(StoryFixture,'Size',property(lambda story:story.text.styles[0]['Size'],resize),raising=False)
    _set_text_size(text,12)
    assert text.styles==[{**style,'Size':12} for style in before]


@pytest.mark.parametrize(('new','expected_method'),[
    ('地层新AB','after'),('新地层AB','before'),('地岩AB','replace')])
def test_native_wide_edits_supply_caret_language_and_charset(monkeypatch,new,expected_method):
    text=TextFixture('地层AB')
    for index,style in enumerate(text.styles):
        style.update(LanguageID=2052 if index<2 else 1033,CharSet=134 if index<2 else 0)
    monkeypatch.setattr(StoryFixture,'_oleobj_',object(),raising=False)
    calls=[]
    def replace(span,value,language,charset):
        calls.append(('replace',language,charset));span.Text=value
    def before(span,value,language,charset):
        calls.append(('before',language,charset));span.Text=value+span.Text
    def after(span,value,language,charset):
        calls.append(('after',language,charset));span.Text=span.Text+value
    for name,method in [('ReplaceWide',replace),('InsertBeforeWide',before),('InsertAfterWide',after)]:
        monkeypatch.setattr(CharacterFixture,name,method,raising=False)
    _set_text_content(text,new)
    assert text.value==new
    assert calls==[(expected_method,2052,134)]


def test_real_script_semantics_are_explicit_and_surrounding_characters_keep_all_properties():
    from types import SimpleNamespace
    from core.appearance import apply_text_style
    from core.contracts import TextStyle
    text=TextFixture('P1q2')
    for style in text.styles:style['CharSpacing']=20.0
    before=copy.deepcopy(text.styles)
    op=TextStyle(op='text.set_style',target='stratum',start=1,count=1,position='subscript',vertical_shift=3,horizontal_shift=-2).model_dump(exclude_none=True)
    apply_text_style(SimpleNamespace(Text=text),op)
    assert text.value=='P1q2'
    assert [text.styles[i] for i in (0,2,3)]==[before[i] for i in (0,2,3)]
    assert text.styles[1]=={**before[1],'Position':1,'VertShift':3,'HorizShift':-2}
    apply_text_style(SimpleNamespace(Text=text),{'start':3,'count':1,'position':'superscript'})
    assert text.styles[3]['Position']==2
    apply_text_style(SimpleNamespace(Text=text),{'start':3,'count':1,'position':'normal'})
    assert text.styles[3]==before[3]
