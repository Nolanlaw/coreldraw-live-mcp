"""Native v21 clone relationships; whole-document propagation is verified by caller."""
from __future__ import annotations

import math
from typing import Any,Literal
from pydantic import model_validator
from core.contract_base import Model,Target
from core.coordinates import PageGeometry

CLONE_LINK_FLAGS=(
    ('fill_linked','FillLinked'),('outline_linked','OutlineLinked'),
    ('shape_linked','ShapeLinked'),('transform_linked','TransformLinked'),
    ('bitmap_color_mask_linked','BitmapColorMaskLinked'))


class CreateClone(Target):
    op:Literal['shape.create_clone']='shape.create_clone'
    dx_mm:float=0
    dy_mm:float=0
    name:str=''


class SetCloneLinks(Target):
    op:Literal['clone.set_links']='clone.set_links'
    fill_linked:bool|None=None
    outline_linked:bool|None=None
    shape_linked:bool|None=None
    transform_linked:bool|None=None
    bitmap_color_mask_linked:bool|None=None

    @model_validator(mode='after')
    def requested_flags(self):
        if all(getattr(self,key) is None for key,_ in CLONE_LINK_FLAGS):
            raise ValueError('SetCloneLinks requires at least one flag')
        return self


class RestoreCloneLinks(Target):
    op:Literal['clone.restore_links']='clone.restore_links'


CLONE_OPERATIONS=(CreateClone,SetCloneLinks,RestoreCloneLinks)
CLONE_OP_NAMES=frozenset(model.model_fields['op'].default for model in CLONE_OPERATIONS)


def _normalize_op(op):
    if op is None:return {}
    if isinstance(op,dict):return dict(op)
    return op.model_dump(exclude_none=True)


def _optional(shape,key):
    try:return getattr(shape,key)
    except AttributeError:
        if hasattr(shape,'_oleobj_'):raise
        return None  # Earlier pure fixtures can omit native interfaces.


def _get_shape_id(shape):
    if shape is None:raise RuntimeError('CLONE_READBACK_FAILED: missing shape')
    value=shape.StaticID
    if value is None or not str(value).strip():
        raise RuntimeError('CLONE_READBACK_FAILED: missing StaticID')
    return str(value)


def read_clone_state(shape):
    sid=_get_shape_id(shape);children=[];collection=_optional(shape,'Clones')
    if collection is not None:
        count=int(collection.Count)
        if count<0:raise RuntimeError('CLONE_READBACK_FAILED: invalid clone count')
        for i in range(1,count+1):
            item=collection.Item(i) if hasattr(collection,'Item') else collection(i)
            cid=_get_shape_id(item)
            if cid==sid:raise RuntimeError('CLONE_READBACK_FAILED: cyclic self StaticID in Clones')
            if cid in children:raise RuntimeError('CLONE_READBACK_FAILED: duplicate child StaticID')
            children.append(cid)
    link=_optional(shape,'CloneLink');parent=None;flags=None
    if link is not None:
        native_parent=link.CloneParent
        if native_parent is None:raise RuntimeError('CLONE_READBACK_FAILED: missing CloneParent')
        parent=_get_shape_id(native_parent)
        if parent==sid:raise RuntimeError('CLONE_READBACK_FAILED: cyclic self StaticID')
        if parent in children:raise RuntimeError('CLONE_READBACK_FAILED: cyclic clone relationship')
        flags={native:bool(getattr(link,native)) for _,native in CLONE_LINK_FLAGS}
    public={key:None if flags is None else flags[native] for key,native in CLONE_LINK_FLAGS}
    return {'shape_id':sid,'is_clone':link is not None,'clone_parent':parent,'clone_parent_id':parent,
        'clone_link':None if flags is None else {**flags,**public},
        'clones':children,'clone_ids':children,**public}


def _editable(shape):
    sid=_get_shape_id(shape)
    if bool(_optional(shape,'Locked')):raise ValueError(f'LOCKED_SHAPE: Shape {sid} is locked')
    layer=_optional(shape,'Layer')
    if layer is not None and not bool(layer.Editable):
        raise ValueError(f'LOCKED_LAYER: Shape {sid} layer is not editable')
    return sid


def _resolve_factor(doc=None,geo=None):
    if geo is not None:return float(geo.factor)
    if doc is not None:return float(PageGeometry.read(doc,doc.ActivePage).factor)
    return 1.0  # Pure fixture compatibility; native creation requires document/geo below.


def preflight_create_clone(source_shape,op=None,doc=None,geo=None):
    if source_shape is None:raise ValueError('INVALID_SOURCE: Source shape is None')
    sid=_editable(source_shape);kind=int(source_shape.Type)
    if kind==23:raise ValueError('UNSUPPORTED_SOURCE: Source is a symbol')
    if kind not in {1,2,3,4,5,6,7}:raise ValueError('UNSUPPORTED_SOURCE: unmodeled native shape type')
    if _optional(source_shape,'CloneLink') is not None:
        raise ValueError('INVALID_SOURCE: Source is already a clone')
    if _optional(source_shape,'ParentGroup') is not None:
        raise ValueError('UNSUPPORTED_SOURCE: Source is inside a group')
    effects=_optional(source_shape,'Effects')
    if effects is not None and int(effects.Count):
        raise ValueError('UNSUPPORTED_SOURCE: Source has effects')
    values=_normalize_op(op);dx=float(values.get('dx_mm',0));dy=float(values.get('dy_mm',0))
    if not all(math.isfinite(x) for x in (dx,dy)):raise ValueError('NON_FINITE_OFFSET: offsets must be finite')
    if geo is None and doc is None and hasattr(source_shape,'_oleobj_'):
        raise ValueError('INVALID_FACTOR: native cloning requires bound document units')
    factor=_resolve_factor(doc,geo)
    if not math.isfinite(factor) or factor<=0:raise ValueError('INVALID_FACTOR: positive finite factor required')
    return {'source_id':sid,'dx_mm':dx,'dy_mm':dy,'factor':factor}


def preflight_restore_clone_links(shape,op=None,doc=None):
    if shape is None:raise ValueError('INVALID_SHAPE: Shape is None')
    if hasattr(shape,'_oleobj_') and int(shape.Type)==6:
        raise ValueError('HOST_LIMITATION: native text clone link restoration crashed CorelDRAW v21; preserve the document until a validated restoration route is available')
    sid=_editable(shape);link=_optional(shape,'CloneLink')
    if link is None:raise ValueError('NOT_A_CLONE: CloneLink is None')
    if link.CloneParent is None:raise ValueError('MISSING_PARENT: CloneParent is None')
    parent=_get_shape_id(link.CloneParent)
    if parent==sid:raise ValueError('CLONE_READBACK_FAILED: cyclic self parent')
    return {'shape_id':sid,'parent_id':parent}


def preflight_set_clone_links(shape,op=None,doc=None):
    result=preflight_restore_clone_links(shape,op,doc);values=_normalize_op(op)
    requested={key:bool(values[key]) for key,_ in CLONE_LINK_FLAGS if values.get(key) is not None}
    if not requested:raise ValueError('NO_FLAGS: at least one link flag is required')
    if doc is not None and not all(requested.values()):
        raise ValueError('HOST_LIMITATION: CorelDRAW v21 ignores setting clone links to False; edit the clone property to create a native local override')
    return {**result,'requested_flags':requested}


def preflight_clone(shape,op,doc=None,geo=None,source_shape=None):
    name=_normalize_op(op).get('op')
    if name=='shape.create_clone':
        return preflight_create_clone(source_shape if source_shape is not None else shape,op,doc,geo)
    if name=='clone.set_links':return preflight_set_clone_links(shape,op,doc)
    if name=='clone.restore_links':return preflight_restore_clone_links(shape,op,doc)
    raise ValueError(f'UNKNOWN_OP: {name}')


def apply_create_clone(source_shape,op=None,doc=None,geo=None):
    values=_normalize_op(op);pre=preflight_create_clone(source_shape,values,doc,geo)
    dx=pre['dx_mm']/pre['factor'];dy=-pre['dy_mm']/pre['factor']
    if not all(math.isfinite(x) for x in (dx,dy)):raise ValueError('NON_FINITE_OFFSET: invalid native offset')
    clone=source_shape.Clone(dx,dy)
    if clone is None:raise RuntimeError('CLONE_FAILED: native Clone returned None')
    if values.get('name'):clone.Name=values['name']
    state=read_clone_state(clone)
    if not state['is_clone'] or state['clone_parent_id']!=pre['source_id']:
        raise RuntimeError('CLONE_FAILED: clone parent does not match source')
    if not all(state[key] for key,_ in CLONE_LINK_FLAGS):
        raise RuntimeError('CLONE_FAILED: initial link flag is not True')
    return clone,{'op':'shape.create_clone','shape_id':state['shape_id'],'source_id':pre['source_id'],
        'parent_id':pre['source_id'],'clone_parent':pre['source_id'],'name':str(clone.Name),
        'clone_link':state['clone_link'],'clones':state['clones'],'dx_native':dx,'dy_native':dy,'factor':pre['factor']}


def apply_set_clone_links(shape,op=None,doc=None):
    values=_normalize_op(op);pre=preflight_set_clone_links(shape,values,doc);before=read_clone_state(shape)
    for key,native in CLONE_LINK_FLAGS:
        if key in pre['requested_flags']:setattr(shape.CloneLink,native,pre['requested_flags'][key])
    after=read_clone_state(shape)
    if after['clone_parent_id']!=before['clone_parent_id']:
        raise RuntimeError('CLONE_VERIFY_FAILED: Clone parent changed during set_links')
    if after['clone_ids']!=before['clone_ids']:
        raise RuntimeError('CLONE_VERIFY_FAILED: child relationships changed')
    for key,native in CLONE_LINK_FLAGS:
        if key in pre['requested_flags']:
            if after[key]!=pre['requested_flags'][key]:raise RuntimeError(f"CLONE_VERIFY_FAILED: Setter no-op for flag '{native}'")
        elif after[key]!=before[key]:raise RuntimeError(f"CLONE_VERIFY_FAILED: Unrequested link change for peer flag '{native}'")
    return shape,{'op':'clone.set_links','shape_id':after['shape_id'],'clone_parent':after['clone_parent_id'],
        'parent_id':after['clone_parent_id'],'clone_link':after['clone_link'],
        'before_link':before['clone_link'],'clones':after['clones']}


def apply_restore_clone_links(shape,op=None,doc=None):
    preflight_restore_clone_links(shape,op,doc);before=read_clone_state(shape)
    shape.CloneLink.RestoreAllLinks();after=read_clone_state(shape)
    if after['clone_parent_id']!=before['clone_parent_id']:
        raise RuntimeError('CLONE_VERIFY_FAILED: Parent changed during RestoreAllLinks')
    if after['clone_ids']!=before['clone_ids']:
        raise RuntimeError('CLONE_VERIFY_FAILED: child relationships changed')
    for key,native in CLONE_LINK_FLAGS:
        if not after[key]:raise RuntimeError(f"CLONE_VERIFY_FAILED: Flag '{native}' was not restored to True")
    return shape,{'op':'clone.restore_links','shape_id':after['shape_id'],'clone_parent':after['clone_parent_id'],
        'parent_id':after['clone_parent_id'],'clone_link':after['clone_link'],'clones':after['clones']}


def apply_clone(shape,op,doc=None,geo=None,source_shape=None):
    name=_normalize_op(op).get('op')
    if name=='shape.create_clone':
        return apply_create_clone(source_shape if source_shape is not None else shape,op,doc,geo)
    if name=='clone.set_links':return apply_set_clone_links(shape,op,doc)
    if name=='clone.restore_links':return apply_restore_clone_links(shape,op,doc)
    raise ValueError(f'UNKNOWN_OP: {name}')
