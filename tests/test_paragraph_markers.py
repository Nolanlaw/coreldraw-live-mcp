"""Actual v21 RTF exports reconcile with independent native body ranges."""
from pathlib import Path
from types import SimpleNamespace as NS
import pytest
from striprtf.striprtf import rtf_to_text
from core.paragraph_markers import reconcile_marker_text,marker_shape_metadata,has_inline_markers
from core.appearance import text_paint_span

HERE=Path(__file__).parent/'fixtures/typography'
BODY='Geology and structural interpretation require accurate editable text. Alpha beta gamma delta. 矿区地质说明。'
SECOND='Protected second paragraph with independent formatting.'


@pytest.mark.parametrize('effect,name',[(1,'bullet'),(2,'drop-cap')])
def test_native_rtf_export_recovers_body_and_drop_cap_without_adding_bullet_to_body(effect,name):
    text=rtf_to_text((HERE/f'native-v21-{name}.rtf').read_text(encoding='utf8'))
    paragraphs=[{'start':0,'text':(BODY if effect==1 else BODY[1:])+'\r','effect':effect,'symbol':'•','font':'Wingdings'},
                {'start':103 if effect==1 else 102,'text':SECOND,'effect':0,'symbol':''}]
    assert reconcile_marker_text(paragraphs,text)=={0:({'kind':'bullet','symbol':'•','font':'Wingdings'} if effect==1 else {'kind':'drop_cap','text':'G'})}


@pytest.mark.parametrize('damage',['missing_letter','changed_body','missing_paragraph','missing_terminator','supplementary_letter'])
def test_incomplete_or_ambiguous_rtf_never_silently_supplies_a_drop_cap(damage):
    paragraphs=[{'start':0,'text':'eology\r','effect':2,'symbol':''},{'start':7,'text':'Second','effect':0,'symbol':''}]
    text={'missing_letter':'eology\nSecond\n','changed_body':'Geologx\nSecond\n',
          'missing_paragraph':'Geology\n','missing_terminator':'Geology\nSecond',
          'supplementary_letter':'𠮷eology\nSecond\n'}[damage]
    with pytest.raises(RuntimeError,match='PARAGRAPH_MARKER_READBACK_FAILED'):
        reconcile_marker_text(paragraphs,text)


def test_marker_metadata_keeps_native_indices_distinct_from_complete_display_text():
    runs=[{'Start':0,'Length':1,'Text':'','inline_marker':{'kind':'drop_cap','text':'G'}},
          {'Start':1,'Length':6,'Text':'eology'}]
    assert marker_shape_metadata(runs)=={'paragraph_markers':[{'start_utf16':0,'count_utf16':1,'kind':'drop_cap','text':'G'}],
        'display_text':'Geology'}
    assert marker_shape_metadata([{'Start':0,'Length':1,'Text':'G'}])=={}
    bullet=[{'Start':0,'Length':1,'Text':'','inline_marker':{'kind':'bullet','symbol':'l','font':'Wingdings'}},
            {'Start':1,'Length':7,'Text':'Geology'}]
    assert marker_shape_metadata(bullet)['display_text']=='Geology'


@pytest.mark.parametrize('effect',[0,1,2])
def test_marker_detection_uses_each_native_paragraph(effect):
    shape=NS(Type=6,Text=NS(Type=1,Story=NS(Paragraphs=NS(Count=2,Item=lambda i:NS(Effect=effect if i==2 else 0)))))
    assert has_inline_markers(shape)==(effect!=0)


def test_an_invisible_overflow_frame_uses_the_real_body_ink_after_its_synthetic_marker():
    marker=NS(Start=0,Length=1,Text='',Effect=1)
    body=NS(Start=1,Length=1,Text='e',Effect=1)
    shape=NS(StaticID=1,Text=NS(Type=1,Overflow=True,
        Frame=NS(Range=None,IsLast=True),Story=NS(Text='e',Length=2,Characters=lambda start,count:marker if start==1 else body)))
    shape.Text.Frames=NS(Count=1,Item=lambda _:NS(FrameShape=shape))
    assert text_paint_span(shape) is body
