"""Document-local style intent must be validated before native writes."""
from types import SimpleNamespace as NS
import pytest
from pydantic import TypeAdapter,Field
from typing import Annotated,Union
from core.named_styles import (NAMED_STYLE_MODELS,prepare_named_style,apply_named_style)

adapter=TypeAdapter(Annotated[Union[tuple(NAMED_STYLE_MODELS)],Field(discriminator='op')])
def op(**data):return adapter.validate_python(data).model_dump(exclude_none=True)


class Style:
    def __init__(self,name,category='fill',default=False):
        self.Name=name;self.CategoryName=category;self.IsObjectDefaults=default
        self.IsStyleSet=category=='style';self.events=[];self.result=True
    def Rename(self,name):self.events.append(('rename',name));return self.result
    def Delete(self):self.events.append(('delete',));return self.result
    def SetPropertyAsString(self,*args):self.events.append(('set',*args));return self.result


class Color:
    IsColorStyle=True
    def __init__(self,name):self.ColorStyleName=name;self.events=[]
    def ModifyColorStyleColor(self,color,harmony):self.events.append(('update',color,harmony))


def document():
    events=[];fill=Style('地层填充');sets=Style('图例规范','style');default=Style('Default Graphic','style',True)
    color=Color('共享地层色')
    def find(name):return next((s for s in [fill,sets,default] if s.Name.casefold()==name.casefold()),None)
    sheet=NS(AllStyles=[fill],AllStyleSets=[sets],ObjectDefaults=[default],AllColorStyles=[color],FindStyle=find)
    for method in ('CreateStyleFromShape','CreateStyleSetFromShape','CreateColorStyle','RenameColorStyle','DeleteColorStyle'):
        setattr(sheet,method,lambda *args,method=method:events.append((method,*args)))
    app=NS(CreateRGBColor=lambda *rgb:NS(ToString=lambda:'RGB255,USER,'+','.join(map(str,rgb))+',100,00000000-0000-0000-0000-000000000000'))
    doc=NS(StyleSheet=sheet,Application=app)
    shape=NS(StaticID=42,Style=NS(GetAllPropertyNames=lambda:['fill','outline','character']),
        ApplyStyle=lambda name:events.append(('ApplyStyle',name)),
        Fill=NS(ApplyUniformFill=lambda color:events.append(('fill',color))),
        Outline=NS(Color=NS(CopyAssign=lambda color:events.append(('outline',color)))))
    return doc,shape,events


@pytest.mark.parametrize('kind',['style.set_fill_rgb','color_style.create','color_style.set_rgb'])
@pytest.mark.parametrize('value',[[True,2,3],[1.0,2,3],[-1,2,3],[256,2,3],[1,2],[1,2,3,4]])
def test_rgb_contract_rejects_implicit_coercion_and_invalid_values(kind,value):
    with pytest.raises(ValueError):op(op=kind,name='x',value=value)


def test_missing_target_unknown_paint_and_unknown_fields_are_rejected():
    for data in [{'op':'style.apply','name':'地层填充'},
        {'op':'color_style.apply','target':'box','name':'共享地层色','paint':'background'},
        {'op':'style.delete','name':'地层填充','force':True}]:
        with pytest.raises(ValueError):op(**data)


def test_native_lookup_collisions_and_system_defaults_are_rejected_before_writes():
    doc,shape,events=document()
    for change in [op(op='style.create_from_shape',target='box',name='图例规范',category='style'),
        op(op='style.create_from_shape',target='box',name='default graphic',category='style'),
        op(op='color_style.create',name='共享地层色',value=[1,2,3]),
        op(op='style.rename',name='Default Graphic',new_name='用户层')]:
        with pytest.raises(ValueError):prepare_named_style(doc,change,shape)
    assert not events and not doc.StyleSheet.AllStyles[0].events


def test_source_category_and_ambiguous_names_do_not_select_an_arbitrary_definition():
    doc,shape,events=document()
    with pytest.raises(ValueError):
        prepare_named_style(doc,op(op='style.create_from_shape',target='box',name='新样式',category='missing'),shape)
    doc.StyleSheet.AllStyleSets.append(Style('地层填充','style'))
    with pytest.raises(ValueError):prepare_named_style(doc,op(op='style.apply',target='box',name='地层填充'),shape)
    assert not events


@pytest.mark.parametrize('kind,name',[('style.delete','地层填充'),('color_style.delete','共享地层色')])
def test_deletion_requires_complete_reference_proof_and_explicit_detach(kind,name):
    doc,shape,events=document();change=op(op=kind,name=name)
    with pytest.raises(ValueError):prepare_named_style(doc,change)
    with pytest.raises(ValueError):prepare_named_style(doc,change,referenced=True)
    prepare_named_style(doc,change,referenced=False)
    prepare_named_style(doc,{**change,'detach_references':True},referenced=True)
    assert not events


def test_apply_uses_document_local_styles_and_native_color_links():
    doc,shape,events=document()
    for change in [op(op='style.apply',target='box',name='地层填充'),
        op(op='color_style.apply',target='box',name='共享地层色'),
        op(op='color_style.apply',target='box',name='共享地层色',paint='outline')]:
        prepare_named_style(doc,change,shape);result=apply_named_style(doc,change,shape)
        assert result['shape_id']=='42'
    assert events==[('ApplyStyle','地层填充'),('fill',doc.StyleSheet.AllColorStyles[0]),('outline',doc.StyleSheet.AllColorStyles[0])]


def test_native_false_returns_are_not_reported_as_success_and_style_fill_is_exact_json():
    doc,shape,events=document();style=doc.StyleSheet.AllStyles[0]
    change=op(op='style.set_fill_rgb',name='地层填充',value=[22,125,95])
    prepare_named_style(doc,change);apply_named_style(doc,change)
    assert style.events==[('set','primaryColor','"RGB255,USER,22,125,95,100,00000000-0000-0000-0000-000000000000"')]
    style.result=False
    for change in [op(op='style.rename',name='地层填充',new_name='新样式'),
        op(op='style.delete',name='地层填充',detach_references=True),change]:
        with pytest.raises(RuntimeError):apply_named_style(doc,change)
