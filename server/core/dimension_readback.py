"""Geometry, text, outline and guards."""
from __future__ import annotations

import math
from .dimension_models import (
    ANGULAR_FIELDS, COMMON_FIELDS, DIMENSION_DETACH, LINEAR_FIELDS, PORTS, requested_style,
)
from .dimension_proofs import label_format_signature
from core.contract_base import Target


def _scalars(obj,names,distances=(),factor=1):
    result={}
    for name in names:
        value=getattr(obj,name)
        if not isinstance(value,(str,int,float,bool)) or isinstance(value,float) and not math.isfinite(value):
            raise RuntimeError(f'DIMENSION_READBACK_FAILED: non-scalar native {name}')
        result[name]=round(float(value)*factor,5) if name in distances else round(value,5) if isinstance(value,float) else value
    return result


def _point_state(point,geo):
    owner=point.Shape
    result={'shape_id':str(owner.StaticID) if owner is not None else None,
            'type':int(point.Type),'reference_data':str(point.ReferenceData),
            'position_mm':[round(v,5) for v in geo.public_point(point.PositionX,point.PositionY)]}
    if result['type']==4:result['bbox_type']=int(point.BBox.Type)
    return result


def _outline_state(outline,geo,read_curve):
    """Read the dimension's own outline, which can differ from Shape.Outline."""
    fields=('AdjustDashes','BehindFill','DashDotLength','Justification','LineCaps','LineJoin',
            'MiterLimit','NibAngle','NibStretch','PenWidth','ScaleWithShape','Size','Type','Width')
    result=_scalars(outline,fields,('DashDotLength','PenWidth','Size','Width'),geo.factor)
    result['color']=str(outline.Color.ToString())
    style=outline.Style
    result['dash_pairs']=[[float(style.DashLength(i)),float(style.GapLength(i))]
                          for i in range(1,int(style.DashCount)+1)]
    result['enhanced_dash']=bool(style.Enhanced)
    result['ps_screen']=_scalars(outline.PSScreen,('Angle','Frequency','Index','Name'))
    for side in ('Start','End'):
        arrow=getattr(outline,side+'Arrow');options=getattr(outline,side+'ArrowOptions')
        record=_scalars(arrow,('BaseOutlineScale','CenterX','CenterY','LineOffset','Name','DisplayName'),
                        ('BaseOutlineScale','CenterX','CenterY','LineOffset'),geo.factor)
        record['curve']=read_curve(arrow.Curve,True)
        record['options']=_scalars(options,('FlipHorizontal','FlipVertical','Length','Width','OffsetX','OffsetY','RotationAngle'),
                                  ('Length','Width','OffsetX','OffsetY'),geo.factor)
        result[side.lower()+'_arrow']=record
    return result


def read_dimension(shape,geo,read_curve):
    if int(shape.Type)!=14:return None
    from core.appearance import resolved_native_style
    from core.constants import SOURCE
    if SOURCE.get('major')!=21:
        raise RuntimeError('DIMENSION_HOST_NOT_VERIFIED: snap getter semantics need exact-version acceptance')
    d=shape.Dimension;kind=int(d.Type)
    if kind not in {0,1}:raise RuntimeError('DIMENSION_READBACK_FAILED: unknown native kind')
    sub=d.Angular if kind else d.Linear
    # Native v21 getters rotate the three angular references. Both IDispatch
    # and direct-vtable probes confirmed this; the factory's measured angle
    # uses the correct input order. Keep the raw getter mapping explicit.
    getters={'center':'Point1','point1':'Point2','point2':'Center'} if kind else {'point1':'Point1','point2':'Point2'}
    points={key:_point_state(getattr(sub,getter),geo) for key,getter in getters.items()}
    positions={key:value['position_mm'] for key,value in points.items()}
    scale=float(shape.Page.Parent.Parent.WorldScale)
    if kind:
        c,p,q=(positions[k] for k in ('center','point1','point2'))
        angle=(math.degrees(math.atan2(q[1]-c[1],q[0]-c[0])-math.atan2(p[1]-c[1],p[0]-c[0]))%360)
        if not bool(sub.Clockwise):angle=(-angle)%360
        measure={'degrees':angle,'radians':math.radians(angle),'gradians':angle/0.9}
    else:
        p,q=(positions[k] for k in ('point1','point2'));mode=int(sub.Type)
        length=({0:abs(p[0]-q[0]),1:abs(p[1]-q[1]),2:math.dist(p,q)})[mode]*scale
        measure={'length_mm':round(length,8)}
    return {'kind':'angular' if kind else 'linear',
            'common':_scalars(d,COMMON_FIELDS,('DistanceFromObject','Overhang','TextLabelGap'),geo.factor),
            'specific':_scalars(sub,ANGULAR_FIELDS if kind else LINEAR_FIELDS,('ReverseTerminatorLength',),geo.factor),
            'style':resolved_native_style(shape.Style.GetProperty('dimension')),
            'label_id':str(d.TextShape.StaticID),
            'label_anchor_mm':[round(v,5) for v in geo.public_point(sub.TextX,sub.TextY)],
            'points':points,'native_point_getters':getters,'world_scale':scale,'measured':measure,
            'outline':_outline_state(d.Outline,geo,read_curve),
            'display_curve_available':shape.DisplayCurve is not None}


def guard_dimension_freeze(op,native_kind):
    from core.constants import SOURCE
    if SOURCE.get('major')==21 and native_kind==0 and op.get('dynamic_text') is False:
        raise ValueError('HOST_DIMENSION_FREEZE_UNSAFE: v21 frozen linear labels move on CDR reopen; '
                         'keep dynamic_text=True or explicitly use dimension.detach for editable parts')


def preflight_dimension(op,index,geo):
    if op['op']==DIMENSION_DETACH:
        shape=index.resolve(op.get('shape_id') or op['target'])
        if int(shape.Type)!=14:raise ValueError('Target is not a native dimension')
        if index.parent_paths[str(shape.StaticID)]:raise ValueError('Detach an existing top-level dimension')
        label=shape.Dimension.TextShape
        if bool(label.Locked) or not bool(label.Layer.Editable):raise ValueError('Dimension label is locked')
        if not int(shape.Shapes.Count) or any(int(child.Type)!=3 for child in shape.Shapes):
            raise ValueError('Inspect unsupported dimension components before detaching')
        return
    if op['op']=='dimension.set_options':
        shape=index.resolve(op.get('shape_id') or op['target'])
        if int(shape.Type)!=14:raise ValueError('Target is not a native dimension')
        guard_dimension_freeze(op,int(shape.Dimension.Type))
        requested_style(op,int(shape.Dimension.Type))
        if set(op)&{'prefix','suffix','precision','units','style','show_units','leading_zero','dynamic_text'}:
            from core.appearance import read_text_runs
            if len(label_format_signature(read_text_runs(shape.Dimension.TextShape)))!=1:
                raise ValueError('Mixed dimension-label formatting requires a role-aware edit; preserve this label')
        return
    guard_dimension_freeze(op,int(op['op']=='dimension.create_angular'))
    from core.fonts import font_plan
    font_plan(op['font_family'],op['prefix']+'0123456789.-°'+op['suffix'])
    refs={}
    for key in ('center','point1','point2'):
        if key not in op:continue
        spec=op[key];shape=index.resolve(spec['shape_id']);sid=str(shape.StaticID)
        if int(shape.Type) not in {1,2,3,4,5,6,7} or index.parent_paths[sid]:
            raise ValueError('Dimension endpoints require existing top-level native drawing objects')
        if bool(shape.Locked) or not bool(shape.Layer.Editable):raise ValueError('Dimension endpoint is locked')
        refs[key]=_point_state(shape.SnapPoints.BBox(PORTS[spec['port']]),geo)
    p,q=refs['point1']['position_mm'],refs['point2']['position_mm']
    if 'center'in refs:
        c=refs['center']['position_mm']
        if math.dist(p,c)<0.0001 or math.dist(q,c)<0.0001:
            raise ValueError('An angular dimension arm must have nonzero length')
    else:
        measure={'horizontal':abs(p[0]-q[0]),'vertical':abs(p[1]-q[1]),'slanted':math.dist(p,q)}[op['kind']]
        if measure<0.0001:raise ValueError('A linear dimension must have nonzero measured length')
