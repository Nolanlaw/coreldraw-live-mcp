"""Native empty paragraphs and UTF-16 offsets must retain complete run coverage."""
from types import SimpleNamespace
import pytest
from core.appearance import read_text_runs,resolved_native_style
from core.operations import _text_paint
from core.text_flow import same_rich_text


def test_skipped_empty_paragraph_separator_is_read_from_the_native_story():
    text='甲\r\r乙'
    def span(start,count):
        return SimpleNamespace(Start=start,Length=count,Text=text[start:start+count],Font='SimSun',Size=12,
            Bold=False,Italic=False,Underline=0,Strikethru=0,Position=0,HorizShift=0,VertShift=0,CharSpacing=20)
    requests=[]
    def chars(start,count):requests.append((start,count));return span(start-1,count)
    story=SimpleNamespace(Text=text,EnumRanges=lambda:[span(0,2),span(3,1)],Characters=chars)
    result=read_text_runs(SimpleNamespace(Type=6,Text=SimpleNamespace(Story=story)))
    assert ''.join(r['Text'] for r in result)==text
    assert requests==[(3,1)]
    assert [(r['Start'],r['Length']) for r in result]==[(0,2),(2,1),(3,1)]


def test_overlapping_enumerated_ranges_fail_instead_of_duplicate_or_missing_text():
    ranges=[SimpleNamespace(Start=0,Length=2,Text='AB'),SimpleNamespace(Start=1,Length=1,Text='B')]
    story=SimpleNamespace(Text='AB',EnumRanges=lambda:ranges)
    with pytest.raises(RuntimeError,match='overlapping'):
        read_text_runs(SimpleNamespace(Type=6,Text=SimpleNamespace(Story=story)))


def test_native_offsets_are_utf16_units_for_astral_text():
    text='A😀\r'
    ranges=[SimpleNamespace(Start=0,Length=3,Text='A😀',Font='Segoe UI',Size=12,Bold=False,Italic=False,
        Underline=0,Strikethru=0,Position=0,HorizShift=0,VertShift=0,CharSpacing=20)]
    def chars(start,count):
        assert (start,count)==(4,1)
        return SimpleNamespace(**{**vars(ranges[0]),'Start':3,'Length':1,'Text':'\r'})
    story=SimpleNamespace(Text=text,EnumRanges=lambda:ranges,Characters=chars)
    result=read_text_runs(SimpleNamespace(Type=6,Text=SimpleNamespace(Story=story)))
    assert ''.join(r['Text'] for r in result)==text


def test_frame_paint_cache_cannot_mask_a_real_character_ink_change():
    cmyk=SimpleNamespace(Type=2,Name='Black',CMYKCyan=0,CMYKMagenta=0,CMYKYellow=0,CMYKBlack=100)
    rgb=SimpleNamespace(Type=5,Name='Black',RGBRed=0,RGBGreen=0,RGBBlue=0)
    character=SimpleNamespace(Fill=SimpleNamespace(Type=1,UniformColor=cmyk),
        Outline=SimpleNamespace(Type=0,Width=0,Color=cmyk))
    shape=SimpleNamespace(Fill=SimpleNamespace(Type=1,UniformColor=cmyk),
        Text=SimpleNamespace(Story=SimpleNamespace(Text='ink',Characters=lambda *_:character)))
    geo=SimpleNamespace(factor=1)
    before=_text_paint(shape,geo,'ink')
    shape.Fill.UniformColor=rgb
    assert _text_paint(shape,geo,'ink')==before
    character.Fill.UniformColor=rgb
    assert _text_paint(shape,geo,'ink')!=before
    assert _text_paint(shape,geo,'') is None


def test_inherited_nested_paint_and_opentype_values_are_read_and_protected():
    import json
    class Style:
        def __init__(self,values):self.values=values
        def GetAllPropertyNames(self):return list(self.values)
        def GetPropertyAsString(self,name):
            value=self.values[name]
            return '{}' if isinstance(value,Style) else json.dumps(value)
        def GetProperty(self,name):return self.values[name]
    paint=Style({'type':'1','primaryColor':'CMYK,0,0,0,100','overprint':'1'})
    style=Style({'fill':paint,'liga':'1','ss03':'2','latin':Style({'font':'Arial','script':'0'})})
    before=resolved_native_style(style)
    assert before['fill']['primaryColor']=='CMYK,0,0,0,100'
    assert before['fill']['overprint']=='1' and before['ss03']=='2'
    paint.values['primaryColor']='RGB,0,0,0'
    assert resolved_native_style(style)!=before


def test_control_only_encoding_context_is_distinct_from_real_font_or_glyph_changes():
    from copy import deepcopy
    row={'Start':0,'Length':1,'Text':'\r','Font':'Arial','Alignment':3,
         'native_styles':{'character':{'RTL':{'font':'Arial','charset':'178','size':'100'}}}}
    changed=deepcopy(row);changed['native_styles']['character']['RTL']['charset']='0'
    assert same_rich_text([row],[changed])
    changed['native_styles']['character']['RTL']['font']='Another Font'
    assert not same_rich_text([row],[changed])
    changed=deepcopy(row);changed['Alignment']=1
    assert not same_rich_text([row],[changed])
    row['Text']='ع';changed=deepcopy(row);changed['native_styles']['character']['RTL']['charset']='0'
    assert not same_rich_text([row],[changed])


def test_rich_text_checks_all_intervals_when_native_range_segmentation_changes():
    one={'Start':0,'Length':3,'Text':'ABC','Bold':False}
    split=[{**one,'Length':1,'Text':'A'},{**one,'Start':1,'Length':2,'Text':'BC'}]
    assert same_rich_text([one],split)
    split[1]['Bold']=True
    assert not same_rich_text([one],split)


def test_frame_paint_query_must_address_the_actual_allocated_character():
    cmyk=SimpleNamespace(Type=2,Name='Black',CMYKCyan=0,CMYKMagenta=0,CMYKYellow=0,CMYKBlack=100)
    character=SimpleNamespace(Start=2,Text='C',Fill=SimpleNamespace(Type=1,UniformColor=cmyk),
        Outline=SimpleNamespace(Type=0,Width=0,Color=cmyk))
    queries=[]
    def evaluate(query):
        queries.append(query)
        return (0,1,1,(),0,0,())  # Wrong first character: must not be trusted.
    shape=SimpleNamespace(Evaluate=evaluate,Text=SimpleNamespace(Type=1,
        Frame=SimpleNamespace(Range=SimpleNamespace(Start=2,Length=1)),
        Story=SimpleNamespace(Text='ABC',Characters=lambda start,count:character)))
    result=_text_paint(shape,SimpleNamespace(factor=1),'ABC')
    assert result['fill']['color']['Type']==2
    assert 'Characters.Item(1,3)' in queries[0]
    shape.Evaluate=lambda query:[2,1,1,(2,'Black'),0,0,()]
    character.Fill=None  # Correctly bound batch result must be usable directly.
    assert _text_paint(shape,SimpleNamespace(factor=1),'ABC')['fill']['color']['Type']==2
