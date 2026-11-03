"""Typed document-local named styles using the native v21 StyleSheet API.

No palette, template, or application defaults are changed. The caller owns the
command group and complete document postflight; helpers never hide native errors.
"""
import json
from typing import Annotated,Literal
from pydantic import Field
from core.contract_base import Model,Target

Channel=Annotated[int,Field(strict=True,ge=0,le=255)]
RGB=tuple[Channel,Channel,Channel]


class Resource(Model):
    name:str=Field(min_length=1)


class NamedStyleCreate(Target,Resource):
    op:Literal['style.create_from_shape']
    category:str=Field(min_length=1,description='Native style category, or style for a complete style set')


class NamedStyleApply(Target,Resource):
    op:Literal['style.apply']


class NamedStyleFill(Resource):
    op:Literal['style.set_fill_rgb']
    value:RGB


class NamedStyleRename(Resource):
    op:Literal['style.rename']
    new_name:str=Field(min_length=1)


class NamedStyleDelete(Resource):
    op:Literal['style.delete']
    detach_references:bool=False


class ColorStyleCreate(Resource):
    op:Literal['color_style.create']
    value:RGB


class ColorStyleApply(Target,Resource):
    op:Literal['color_style.apply']
    paint:Literal['fill','outline']='fill'


class ColorStyleUpdate(Resource):
    op:Literal['color_style.set_rgb']
    value:RGB


class ColorStyleRename(Resource):
    op:Literal['color_style.rename']
    new_name:str=Field(min_length=1)


class ColorStyleDelete(Resource):
    op:Literal['color_style.delete']
    detach_references:bool=False


NAMED_STYLE_MODELS=(NamedStyleCreate,NamedStyleApply,NamedStyleFill,NamedStyleRename,
    NamedStyleDelete,ColorStyleCreate,ColorStyleApply,ColorStyleUpdate,ColorStyleRename,ColorStyleDelete)
NAMED_STYLE_OPS={'style.create_from_shape','style.apply','style.set_fill_rgb','style.rename','style.delete',
    'color_style.create','color_style.apply','color_style.set_rgb','color_style.rename','color_style.delete'}


def _all_styles(sheet):
    return [*sheet.AllStyles,*sheet.AllStyleSets,*sheet.ObjectDefaults]


def _style(sheet,name):
    matches=[style for style in _all_styles(sheet) if str(style.Name)==name]
    if len(matches)!=1:raise ValueError('Named style is missing or ambiguous: '+name)
    value=matches[0]
    if bool(value.IsObjectDefaults) or str(value.CategoryName)=='symmetry' or str(value.Name)=='~symmetry~':
        raise ValueError('Object defaults and native system styles are protected')
    return value


def _color_style(sheet,name):
    matches=[color for color in sheet.AllColorStyles if str(color.ColorStyleName)==name]
    if len(matches)!=1 or not bool(matches[0].IsColorStyle):
        raise ValueError('Color style is missing, ambiguous or no longer linked: '+name)
    return matches[0]


def _available_name(sheet,name,*,color=False,excluding=None):
    if color:
        collision=any(str(item.ColorStyleName)==name for item in sheet.AllColorStyles)
    else:
        collision=any(str(item.Name)==name for item in _all_styles(sheet)) or sheet.FindStyle(name) is not None
    if name!=excluding and collision:raise ValueError('Style name already exists: '+name)
    if not color and name=='~symmetry~':raise ValueError('Native system style name is reserved')


def prepare_named_style(doc,op,shape=None,*,referenced=None):
    """Read-only preflight. Deletion requires the caller's complete reference proof."""
    kind=op['op'];sheet=doc.StyleSheet
    if kind not in NAMED_STYLE_OPS:raise ValueError('Unknown named style operation')
    if kind in {'style.create_from_shape','style.apply','color_style.apply'} and shape is None:
        raise ValueError('This operation requires one resolved shape')
    is_color=kind.startswith('color_style.')
    if kind.endswith('.create') or kind=='style.create_from_shape':
        _available_name(sheet,op['name'],color=is_color)
        if kind=='style.create_from_shape' and op['category']!='style':
            if op['category'] not in list(shape.Style.GetAllPropertyNames() or ()):
                raise ValueError('Source shape does not support the requested native style category')
        return
    value=_color_style(sheet,op['name']) if is_color else _style(sheet,op['name'])
    if kind=='style.apply' and not bool(value.IsStyleSet):
        if str(value.CategoryName) not in list(shape.Style.GetAllPropertyNames() or ()):
            raise ValueError('Target shape does not support this native style category')
    if kind=='style.set_fill_rgb' and str(value.CategoryName)!='fill':
        raise ValueError('A fill-category style is required')
    if kind.endswith('.rename'):_available_name(sheet,op['new_name'],color=is_color,excluding=op['name'])
    if kind.endswith('.delete'):
        if type(referenced) is not bool:raise ValueError('Complete reference proof is required before deleting a style')
        if referenced and not op['detach_references']:
            raise ValueError('Referenced style requires explicit detach_references=True')


def _confirmed(value,action):
    if not value:raise RuntimeError('NATIVE_STYLE_WRITE_REJECTED: '+action)


def apply_named_style(doc,op,shape=None):
    kind=op['op'];sheet=doc.StyleSheet;name=op['name']
    receipt={'op':kind,'resource_name':name}
    if shape is not None:receipt['shape_id']=str(shape.StaticID)
    if kind=='style.create_from_shape':
        if op['category']=='style':sheet.CreateStyleSetFromShape(shape,name,False)
        else:sheet.CreateStyleFromShape(shape,op['category'],name,False)
        receipt['category']=op['category']
    elif kind=='style.apply':
        receipt['category']=str(_style(sheet,name).CategoryName)
        shape.ApplyStyle(name)
    elif kind=='style.set_fill_rgb':
        color=doc.Application.CreateRGBColor(*op['value'])
        _confirmed(_style(sheet,name).SetPropertyAsString('primaryColor',json.dumps(str(color.ToString()))),kind)
    elif kind=='style.rename':_confirmed(_style(sheet,name).Rename(op['new_name']),kind)
    elif kind=='style.delete':_confirmed(_style(sheet,name).Delete(),kind)
    elif kind=='color_style.create':
        sheet.CreateColorStyle(name,doc.Application.CreateRGBColor(*op['value']),-1,-1,False)
    elif kind=='color_style.apply':
        color=_color_style(sheet,name)
        if op['paint']=='fill':shape.Fill.ApplyUniformFill(color)
        else:shape.Outline.Color.CopyAssign(color)
        receipt['paint']=op['paint']
    elif kind=='color_style.set_rgb':
        _color_style(sheet,name).ModifyColorStyleColor(doc.Application.CreateRGBColor(*op['value']),False)
    elif kind=='color_style.rename':sheet.RenameColorStyle(name,op['new_name'])
    elif kind=='color_style.delete':sheet.DeleteColorStyle(name)
    else:raise ValueError('Unknown named style operation')
    if kind.endswith('.rename'):receipt['new_name']=op['new_name']
    return receipt
