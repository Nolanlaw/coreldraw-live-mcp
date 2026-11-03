"""Wide replacement rejects an empty BSTR on v21; deletion uses native Delete."""
from copy import deepcopy

import pytest

from test_text_utf16 import prepared,NativeUTF16Story,NativeUTF16Character
from tools.text import _set_text_content


@pytest.mark.parametrize('old,new,remaining',[
    ('ABCD','ACD',[0,2,3]),('ABCD','BCD',[1,2,3]),('ABCD','ABC',[0,1,2]),
    ('地层AB','',[]),('A𠀀BC','ABC',[0,2,3]),('A--B--C','ABC',[0,3,6])])
def test_native_delete_keeps_every_surviving_character_format_and_uses_fresh_utf16_ranges(monkeypatch,old,new,remaining):
    text=prepared(old)
    for i,style in enumerate(text.styles):style.update(LanguageID=2052+i,CharSet=134,RangeKerning=12,CharAngle=0)
    before=deepcopy(text.styles);calls=[]
    monkeypatch.setattr(NativeUTF16Story,'_oleobj_',object(),raising=False)
    def replace(span,value,*args):
        if not value:raise ValueError('Native TextRange requires nonempty Text')
        span.Text=value
    def delete(span):
        calls.append((span.start,span.count));span.Text=''
    monkeypatch.setattr(NativeUTF16Character,'ReplaceWide',replace,raising=False)
    monkeypatch.setattr(NativeUTF16Character,'Delete',delete,raising=False)
    _set_text_content(text,new)
    assert text.value==new and text.styles==[before[i] for i in remaining]
    assert calls and [first for first,count in calls]==sorted((first for first,count in calls),reverse=True)
