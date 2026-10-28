"""Regression coverage for Corel 2019's bounded, stale TextRange objects."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'server'))
from tools.text import _set_text_content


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
