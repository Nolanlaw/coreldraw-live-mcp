"""An empty-frame repair may clear only a verified independent full-story copy."""
from types import SimpleNamespace

import pytest

from core.text_flow import _trim_independent_frame_copy


def fixture(text,chain=1):
    calls=[]
    story=SimpleNamespace(Text=text)
    def characters(start,count):
        calls.append((start,count))
        return SimpleNamespace(Delete=lambda:setattr(story,'Text',''))
    story.Characters=characters
    return SimpleNamespace(Text=SimpleNamespace(Story=story,Frames=SimpleNamespace(Count=chain))),calls


def test_empty_frame_whole_story_copy_is_cleared_in_native_utf16_units():
    shape,calls=fixture('A😀B')
    _trim_independent_frame_copy(shape,'A😀B',4,0)
    assert calls==[(1,4)] and shape.Text.Story.Text==''


@pytest.mark.parametrize('text,chain', [('different story',1),('original',2)])
def test_shared_or_unexpected_story_is_rejected_without_deleting_any_character(text,chain):
    shape,calls=fixture(text,chain)
    with pytest.raises(RuntimeError,match='unexpected empty-frame duplicate or shared story'):
        _trim_independent_frame_copy(shape,'original',len('original'),0)
    assert not calls and shape.Text.Story.Text==text
