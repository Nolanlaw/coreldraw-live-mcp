"""Cover invisible overflow allocation and safe, complete UTF16 copy trimming."""
from types import SimpleNamespace as S
import pytest
from core.text_flow import detached_interval_utf16,_trim_independent_frame_copy,slice_runs,rich_text_difference


def frame(sid,span=None,overflow=False,last=False):
    return S(StaticID=sid,Text=S(Overflow=overflow,Frame=S(IsLast=last,Range=span)))


def test_empty_last_frame_keeps_unallocated_overflow_including_separator():
    a=frame(1,S(Start=0,Length=58));b=frame(2,S(Start=59,Length=60))
    tail=frame(3,overflow=True,last=True)
    assert detached_interval_utf16(tail,[a,b,tail],'x'*119+'\r'+'z'*679)==(119,680)
    tail.Text.Overflow=False
    assert detached_interval_utf16(tail,[a,b,tail],'x'*799)==(799,0)


def test_no_frame_can_display_text_so_all_overflow_belongs_to_last():
    a=frame(1);tail=frame(2,overflow=True,last=True)
    assert detached_interval_utf16(tail,[a,tail],'A😀B')==(0,4)


class Story:
    def __init__(self,text):self.raw=text.encode('utf-16-le');self.deletes=[]
    @property
    def Text(self):return self.raw.decode('utf-16-le')
    def Characters(self,start,count):
        def delete():
            self.deletes.append((start,count));lo=(start-1)*2;hi=lo+count*2
            self.raw=self.raw[:lo]+self.raw[hi:]
        return S(Delete=delete)


def test_trim_uses_native_units_and_does_not_split_a_surrogate_pair():
    story=Story('A😀中B');copy=S(Text=S(Story=story,Frames=S(Count=1)))
    _trim_independent_frame_copy(copy,'A😀中B',1,3)
    assert story.Text=='😀中'
    assert story.deletes==[(5,1),(1,1)]


def test_shared_or_unexpected_copy_is_rejected_before_deleting_text():
    story=Story('ABC');copy=S(Text=S(Story=story,Frames=S(Count=2)))
    with pytest.raises(RuntimeError,match='shared story'):_trim_independent_frame_copy(copy,'ABC',1,1)
    assert story.Text=='ABC' and not story.deletes


def test_sliced_control_and_materialized_uniform_paint_compare_source_ink_only():
    from copy import deepcopy
    original=[{'Start':0,'Length':2,'Text':'A\r','native_styles':{'character':{
        'fill':{'type':'1','primaryColor':'RGB black','secondaryColor':'parent default white'}}}}]
    wanted=slice_runs(original,1,2);actual=deepcopy(wanted)
    actual[0]['native_styles']['character']['fill'].pop('secondaryColor')
    assert rich_text_difference(wanted,actual) is None
    actual[0]['native_styles']['character']['fill']['primaryColor']='CMYK black'
    assert rich_text_difference(wanted,actual) is not None


@pytest.mark.parametrize('text,kind',[('A','1'),('\r','2')])
def test_regular_glyph_and_nonuniform_secondary_colors_remain_strict(text,kind):
    from copy import deepcopy
    before=[{'Start':0,'Length':1,'Text':text,'native_styles':{'character':{
        'fill':{'type':kind,'primaryColor':'black','secondaryColor':'original'}}}}]
    after=deepcopy(before);after[0]['native_styles']['character']['fill']['secondaryColor']='changed'
    assert rich_text_difference(before,after) is not None
