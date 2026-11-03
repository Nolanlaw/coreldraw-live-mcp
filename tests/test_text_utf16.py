"""Public character offsets are Unicode scalars; native COM offsets are UTF-16."""
from types import SimpleNamespace

import pytest

from test_text_content import TextFixture, StoryFixture, CharacterFixture
from core.appearance import apply_text_style
from core.fonts import font_plan, preserve_text_format
from tools.text import _set_text_content, _set_text_bold


class NativeUTF16Text(TextFixture):
    @property
    def Story(self):
        return NativeUTF16Story(self, len(self.value))


class NativeUTF16Story(StoryFixture):
    def Characters(self, start, count):
        boundaries = [0]
        for char in self.text.value[:self.length]:
            boundaries.append(boundaries[-1] + (2 if ord(char) > 0xFFFF else 1))
        # A native glyph range must include both halves of a surrogate pair.
        if start - 1 not in boundaries or start - 1 + count not in boundaries:
            raise ValueError('range splits a surrogate pair or exceeds the story')
        first = boundaries.index(start - 1)
        last = boundaries.index(start - 1 + count)
        return NativeUTF16Character(self.text, first, last - first)


class NativeUTF16Character(CharacterFixture):
    def __setattr__(self, name, value):
        if name == 'Text':
            super().__setattr__(name, value)
        else:
            for style in self.text.styles[self.start:self.start+self.count]:
                style[name] = value


def prepared(value):
    text = NativeUTF16Text(value)
    for style in text.styles:
        style['CharSpacing'] = 20.0
    return text


def test_scalar_style_range_after_and_across_supplementary_characters():
    text = prepared('A😀中𠮷B')
    before = [dict(s) for s in text.styles]
    apply_text_style(SimpleNamespace(Text=text), {'start':2, 'count':2, 'bold':False,
                                                'position':'subscript'})
    assert text.value == 'A😀中𠮷B'
    assert text.styles == [before[0], before[1],
                           {**before[2], 'Bold':False, 'Position':1},
                           {**before[3], 'Bold':False, 'Position':1}, before[4]]


@pytest.mark.parametrize(('old', 'new'), [
    ('A😀中𠮷B', 'A😀文中𠮷B'),
    ('A😀中𠮷B', '前A😀中𠮷B'),
    ('A😀中𠮷B', 'A😀中𠮷B后'),
    ('A😀中𠮷B', 'A中𠮷B'),
    ('A😀中𠮷B', 'A😀中B'),
    ('A😀中𠮷B', 'A𠮷中😀B'),
])
def test_minimal_content_edits_never_split_native_surrogate_pairs(old, new):
    text = prepared(old)
    _set_text_content(text, new)
    assert text.value == new


def test_preservation_and_bold_cover_native_units_without_splitting_pairs():
    text = prepared('A😀中𠮷B')
    before = [dict(s) for s in text.styles]
    with preserve_text_format(text.Story):
        for style in text.styles:
            style.update(Size=99, Bold=False, Italic=True)
    assert text.styles == before
    _set_text_bold(text, True)
    assert all(s['Bold'] for s in text.styles)


def test_fallback_ranges_use_native_utf16_offsets(monkeypatch):
    import core.fonts as fonts
    monkeypatch.setattr(fonts, 'glyph_coverage', lambda font, content: {
        'missing_glyphs':['𠮷'] if font == 'primary' else [],
        'resolved_font':font})
    report = font_plan('primary', 'A😀中𠮷B', 'fallback')
    assert report['fallback_ranges'] == [
        {'start':5, 'count':2, 'font':'fallback', 'text':'𠮷'}]
