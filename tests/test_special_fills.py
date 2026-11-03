"""Parameter lifetime, native quantization and preservation for special fills."""
import gc
import json
import weakref
from copy import deepcopy
from types import SimpleNamespace as NS

import pytest
from pydantic import TypeAdapter

from core.special_fills import (
    HatchFill, TextureFill, PostScriptFill, _texture_parameters,
    apply_special_fill, read_special_fill, verify_special_fill, quantize_texture_rgb,
)


class Color:
    def __init__(self,*rgb): self.RGBRed,self.RGBGreen,self.RGBBlue=rgb
    def ToString(self): return json.dumps([self.RGBRed,self.RGBGreen,self.RGBBlue])


class Style:
    def __init__(self,values): self.values=values
    def GetAllPropertyNames(self): return tuple(self.values)
    def GetPropertyAsString(self,key): return json.dumps(self.values[key])


class Properties:
    def __init__(self,texture): self.texture=texture
    @property
    def Count(self): return len(self.texture.data)
    def Item(self,index): return Property(self,index)


class Property:
    def __init__(self,owner,index): self.owner=weakref.ref(owner);self.index=index-1
    def row(self):
        owner=self.owner()
        if owner is None: raise RuntimeError('Native property collection was released')
        return owner.texture.data[self.index]
    @property
    def Name(self): return self.row()['name']
    @property
    def Type(self): return self.row()['type']
    @property
    def Value(self): return self.row()['value']
    @Value.setter
    def Value(self,value):
        row=self.row()
        if isinstance(value,Color) and (value.RGBRed,value.RGBGreen,value.RGBBlue)==(40,80,120):
            value=Color(41,79,120)  # Actual v21 probe: integer-percentage color storage.
        row['value']=value
        owner=self.owner()
        if owner.texture.corrupt and row['name']=='Texture': owner.texture.data[1]['value']=99


class Texture:
    LibraryName='Samples';TextureName='Banded malachite';StyleName='Mineral.Fractal 3 Colors'
    TileWidth=5.;TileHeight=5.;OriginX=0.;OriginY=0.;RotationAngle=0.;SkewAngle=0.
    MirrorFillX=False;MirrorFillY=False;TransformWithShape=True;Resolution=300;TileOffset=0;TileOffsetType=0
    def __init__(self,corrupt=False):
        self.corrupt=corrupt
        self.data=[{'name':'Texture','type':0,'value':23318}, {'name':'Density','type':0,'value':0},
                   {'name':'1st mineral','type':1,'value':Color(0,71,51)}]
    @property
    def Properties(self): return Properties(self)


class PostScript:
    Index=1;Name='Reptiles'
    def __init__(self): self.values=[4,60,30,0,8]
    def Properties(self,i): return self.values[i-1]
    def SetProperties(self,i,value): self.values[i-1]=value


class Fill:
    Type=1
    def __init__(self,corrupt=False): self.corrupt=corrupt
    def ApplyTextureFill(self,name,library):
        assert (name,library)==('Banded malachite','Samples')
        self.Type=8;self.Texture=Texture(self.corrupt);return self.Texture
    def ApplyPostscriptFill(self,index):
        assert index==1
        self.Type=3;self.PostScript=PostScript();return self.PostScript


def fixtures(corrupt=False):
    fill=Fill(corrupt)
    def get_style(key):
        assert key=='fill'
        return Style({'type':'11','textureInfo':'native procedural factory and all parameters'} if fill.Type==8 else
                     {'type':'6','numParams':str(len(fill.PostScript.values)),'userFunction':'F/Reptiles'})
    shape=NS(Type=1,Locked=False,Layer=NS(Editable=True),Effects=NS(Count=0),Fill=fill,Style=NS(GetProperty=get_style))
    geo=NS(factor=25.4,point=lambda x,y:(x/25.4,-y/25.4),public_point=lambda x,y:(x*25.4,-y*25.4))
    return shape,NS(CreateRGBColor=lambda *rgb:Color(*rgb)),geo


def texture_op(**changes):
    return {'op':'fill.set_texture','target':'sample','library_name':'Samples',
            'texture_name':'Banded malachite',**changes}


def test_collection_lifetime_reproduces_the_native_fault_and_reader_keeps_owner_alive():
    texture=Texture()
    dangling=texture.Properties.Item(1)
    gc.collect()
    with pytest.raises(RuntimeError,match='released'): _=dangling.Name
    actual=_texture_parameters(texture)
    assert [p['name'] for p in actual]==['Texture','Density','1st mineral']
    assert actual[0]['number']==23318 and actual[2]['rgb']==(0,71,51)


def test_texture_applies_physical_units_and_quantized_rgb_and_retains_unrequested_parameters():
    shape,app,geo=fixtures()
    op=texture_op(tile_width_mm=7,tile_height_mm=9,origin_x_mm=3,origin_y_mm=4,
        parameters=[{'name':'Texture','number':11321},{'name':'1st mineral','rgb':[40,80,120]}])
    actual=apply_special_fill(shape,op,app,geo)['texture']
    assert actual['tile_width_mm']==7 and actual['tile_height_mm']==9
    assert (actual['origin_x_mm'],actual['origin_y_mm'])==(3,4)
    assert actual['parameters'][1]['number']==0
    assert actual['parameters'][2]['rgb']==(41,79,120)
    assert shape.Fill.Texture.TileWidth==pytest.approx(7/25.4)
    assert actual['rgb_parameter_quantization']=='integer_percentage_channels'


def test_coupled_native_setter_cannot_change_unrequested_texture_parameter():
    shape,app,geo=fixtures(corrupt=True)
    with pytest.raises(RuntimeError,match='unrequested parameter'):
        apply_special_fill(shape,texture_op(parameters=[{'name':'Texture','number':11321}]),app,geo)


def test_unknown_property_and_wrong_native_property_type_fail_explicitly():
    for param in ({'name':'missing','number':2},{'name':'Density','rgb':[1,2,3]}):
        shape,app,geo=fixtures()
        with pytest.raises(ValueError): apply_special_fill(shape,texture_op(parameters=[param]),app,geo)


def test_texture_numeric_readback_retains_fractional_native_values_and_rejects_unknown_type():
    texture=Texture();texture.data[0]['value']=1.25
    assert _texture_parameters(texture)[0]['number']==1.25
    texture.data[0]['type']=99
    with pytest.raises(RuntimeError,match='unsupported native texture property type'):_texture_parameters(texture)


def test_postscript_all_parameters_roundtrip_and_count_mismatch_is_rejected():
    shape,app,geo=fixtures()
    op={'op':'fill.set_postscript','target':'sample','preset_index':1,'parameters':[5,75,30,0,8]}
    actual=apply_special_fill(shape,op,app,geo)
    assert actual['postscript']['parameters']==[5,75,30,0,8]
    bad=deepcopy(actual);bad['postscript']['parameters'][2]=99
    with pytest.raises(RuntimeError,match='parameter 3 mismatch'):verify_special_fill(bad,op)
    with pytest.raises(ValueError,match='all 5 parameters'):
        apply_special_fill(shape,{**op,'parameters':[5,75]},app,geo)


def test_missing_native_style_or_required_readback_field_cannot_pass_default_comparison():
    shape,app,geo=fixtures();op=texture_op()
    actual=apply_special_fill(shape,op,app,geo)
    for field in ('fill_style','parameters','rotation_degrees','style_name'):
        bad=deepcopy(actual);bad['texture'].pop(field)
        with pytest.raises(RuntimeError,match='incomplete'):verify_special_fill(bad,op)


@pytest.mark.parametrize('model,value',[
    (TextureFill,texture_op(parameters=[{'name':'x','number':1,'rgb':[1,2,3]}])),
    (TextureFill,texture_op(parameters=[{'name':'x','serialized':'arbitrary native string'}])),
    (TextureFill,texture_op(parameters=[{'name':'x','number':1},{'name':'x','number':2}])),
    (PostScriptFill,{'target':'s','preset_index':1,'parameters':[1.5]}),
    (HatchFill,{'target':'s','patterns':[{'angle_degrees':45,'spacing_mm':2,'dash_pattern':[0,2]}]}),
])
def test_models_reject_ambiguous_ignored_or_unrepresentable_native_parameters(model,value):
    with pytest.raises(ValueError):TypeAdapter(model).validate_python(value)


def test_texture_rgb_quantization_matches_observed_native_example_and_endpoints():
    assert quantize_texture_rgb((40,80,120))==(41,79,120)
    assert quantize_texture_rgb((0,255,128))==(0,255,128)
