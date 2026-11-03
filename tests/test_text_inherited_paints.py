"""Independent frame duplication must not lose inherited paint protection."""
import json
from types import SimpleNamespace

from core.appearance import read_native_styles


class Paint:
    def __init__(self, values): self.values = values
    def GetAllPropertyNames(self): return tuple(self.values)
    def GetPropertyAsString(self, key): return json.dumps(self.values[key])


def text_shape(local_paints, fill):
    outline = Paint({'type': '0', 'width': '0', 'widelineWidth': '762', 'overprint': '0'})
    character = SimpleNamespace(GetProperty=lambda key: fill if key == 'fill' else outline)

    class Root:
        def GetOverridePropertyNames(self): return ('character',)
        def GetPropertyAsString(self, key):
            if key == 'character':
                return json.dumps({'latin': {'font': 'Arial'}, **({'fill': {'type': '1'}, 'outline': {}} if local_paints else {})})
            return '{}'
        def GetProperty(self, key):
            assert key == 'character'
            return character

    root=Root()
    return SimpleNamespace(_oleobj_=object(), Type=6, Style=root, Outline=SimpleNamespace(Type=0),
                           Text=SimpleNamespace(Type=1,Frame=SimpleNamespace(Range=SimpleNamespace(Start=0,Length=1)),
                               Story=SimpleNamespace(Text='A',Characters=lambda *_:SimpleNamespace(Text='A',ObjectStyle=root),
                                   Paragraphs=SimpleNamespace(Count=1,Item=lambda _:SimpleNamespace(Effect=0)))))


def test_sparse_frame_style_and_explicit_paint_resolve_to_the_same_complete_native_state():
    fill = Paint({'type': '1', 'primaryColor': 'CMYK,0,0,0,100', 'angle': '0', 'anisotropic': '1', 'overprint': '0'})
    explicit = read_native_styles(text_shape(True, fill))
    inherited = read_native_styles(text_shape(False, fill))
    assert inherited == explicit
    assert inherited['fill']['anisotropic'] == '1'
    assert inherited['outline']['widelineWidth'] == '762'
    fill.values['primaryColor'] = 'RGB,0,0,0'
    assert read_native_styles(text_shape(False, fill)) != inherited


def test_frame_rgb_cache_cannot_override_real_cmyk_glyph_paint_or_hide_glyph_change():
    cmyk=Paint({'type':'1','primaryColor':'CMYK,0,0,0,100','overprint':'0'})
    rgb=Paint({'type':'1','primaryColor':'RGB,0,0,0','overprint':'0'})
    shape=text_shape(True,cmyk)
    before=read_native_styles(shape)
    shape.Style=text_shape(True,rgb).Style
    assert read_native_styles(shape)==before
    shape.Text.Story.Characters=text_shape(True,rgb).Text.Story.Characters
    assert read_native_styles(shape)!=before


def test_linked_frame_paint_uses_its_allocated_glyph_not_the_first_glyph_of_the_shared_story():
    cmyk=Paint({'type':'1','primaryColor':'CMYK,0,0,0,100','overprint':'0'})
    rgb=Paint({'type':'1','primaryColor':'RGB,0,0,0','overprint':'0'})
    original=text_shape(True,cmyk)
    rgb_style=text_shape(True,rgb).Style
    original.Text.Frame.Range.Start=1
    original.Text.Story.Text='AB'
    requests=[]
    def character(start,count):
        requests.append((start,count))
        return SimpleNamespace(Text='A' if start==1 else 'B',ObjectStyle=original.Style if start==1 else rgb_style)
    original.Text.Story.Characters=character
    before=read_native_styles(original)
    assert before['fill']['primaryColor']=='RGB,0,0,0'
    assert all(start==2 for start,count in requests)
    detached=text_shape(True,rgb)
    detached.Text.Story.Text='B'
    assert read_native_styles(detached)==before


def test_invisible_overflow_uses_first_pending_glyph_and_keeps_its_real_color_model():
    cmyk=Paint({'type':'1','primaryColor':'CMYK,0,0,0,100','overprint':'0'})
    rgb=Paint({'type':'1','primaryColor':'RGB,0,0,0','overprint':'0'})
    tail=text_shape(True,cmyk);tail.StaticID=2
    tail.Text.Frame.Range=None;tail.Text.Frame.IsLast=True;tail.Text.Overflow=True
    previous=SimpleNamespace(StaticID=1,Text=SimpleNamespace(Frame=SimpleNamespace(Range=SimpleNamespace(Start=0,Length=1))))
    frames=[previous,tail]
    tail.Text.Frames=SimpleNamespace(Count=2,Item=lambda i:SimpleNamespace(FrameShape=frames[i-1]))
    tail.Text.Story.Text='AB';rgb_style=text_shape(True,rgb).Style;requests=[]
    def character(start,count):
        requests.append((start,count))
        return SimpleNamespace(Text='A' if start==1 else 'B',ObjectStyle=tail.Style if start==1 else rgb_style)
    tail.Text.Story.Characters=character
    before=read_native_styles(tail)
    assert before['fill']['primaryColor']=='RGB,0,0,0'
    assert requests and all(start==2 for start,count in requests)
    detached=text_shape(True,rgb);detached.Text.Story.Text='B'
    assert read_native_styles(detached)==before
    # A genuinely empty tail retains its frame default; it has no pending ink.
    tail.Text.Overflow=False
    assert read_native_styles(tail)['fill']['primaryColor']=='CMYK,0,0,0,100'
