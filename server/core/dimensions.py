"""Associative dimensions through the installed v21 public object model.

Endpoints are native snap references, not copied coordinates. All geometry at
this boundary uses page-top-left millimetres; enum maps follow VGCoreAuto.tlb.
"""
from __future__ import annotations

import math
from typing import Literal
from pydantic import Field, model_validator
from core.contract_base import Model, Target

PORTS={'top_right':1,'top':2,'top_left':3,'left':4,'bottom_left':5,
       'bottom':6,'bottom_right':7,'right':8,'center':9}
LINEAR_TYPES={'horizontal':0,'vertical':1,'slanted':2}
LINEAR_UNITS={'in_symbol':0,'in':1,'inches':2,'ft_symbol':3,'ft':4,
    'mi':5,'miles':6,'yd':7,'yards':8,'m':9,'meters':10,'km':11,
    'kilometers':12,'cm':13,'centimeters':14,'mm':15,'millimeters':16,
    'picas':17,'points':18,'ciceros':19,'didots':20}
ANGULAR_UNITS={'degrees':0,'radians':1,'gradians':2,'degree_symbol':3}
STYLES={'decimal':0,'fractional':1,'engineering':2,'architectural':3}
PLACEMENTS={'above':0,'within':1,'below':2}


class SnapReference(Model):
    shape_id:str=Field(min_length=1)
    port:Literal['top','right','bottom','left','center','top_left','top_right','bottom_left','bottom_right']


class DimensionAppearance(Model):
    text_x:float
    text_y:float
    precision:int=Field(default=2,ge=0,le=10)
    show_units:bool=True
    boxed_text:bool=False
    leading_zero:bool=True
    prefix:str=''
    suffix:str=''
    outline_width_mm:float=Field(default=0.2,gt=0)
    outline_rgb:tuple[int,int,int]=(0,0,0)
    font_family:str=Field(default='Arial',min_length=1)
    font_size_pt:float=Field(default=11,gt=0)
    text_rgb:tuple[int,int,int]=(0,0,0)
    dynamic_text:bool=True
    text_centered:bool=False
    name:str=''
    layer:str=''

    @model_validator(mode='after')
    def valid_colors(self):
        if any(not 0<=c<=255 for rgb in (self.outline_rgb,self.text_rgb) for c in rgb):
            raise ValueError('Dimension RGB channels must be in 0..255')
        return self


class CreateLinearDimension(DimensionAppearance):
    op:Literal['dimension.create_linear']
    point1:SnapReference
    point2:SnapReference
    kind:Literal['horizontal','vertical','slanted']='horizontal'
    units:Literal[tuple(LINEAR_UNITS)]='mm'
    style:Literal['decimal','fractional','engineering','architectural']='decimal'
    placement:Literal['above','within','below']='within'
    horizontal_text:bool=False


class CreateAngularDimension(DimensionAppearance):
    op:Literal['dimension.create_angular']
    center:SnapReference
    point1:SnapReference
    point2:SnapReference
    units:Literal['degrees','radians','gradians','degree_symbol']='degree_symbol'
    clockwise:bool=False


class SetDimensionOptions(Target):
    op:Literal['dimension.set_options']
    precision:int|None=Field(default=None,ge=0,le=10)
    show_units:bool|None=None
    boxed_text:bool|None=None
    leading_zero:bool|None=None
    prefix:str|None=None
    suffix:str|None=None
    dynamic_text:bool|None=None
    text_x:float|None=None
    text_y:float|None=None
    text_centered:bool|None=None
    horizontal_text:bool|None=None
    placement:Literal['above','within','below']|None=None
    units:Literal[tuple((*LINEAR_UNITS,*ANGULAR_UNITS))]|None=None
    style:Literal['decimal','fractional','engineering','architectural']|None=None
    clockwise:bool|None=None
    extension_lines_visible:bool|None=None
    inner_extension_lines_visible:bool|None=None
    gap_on_free_extension_visible:bool|None=None
    distance_from_object_mm:float|None=Field(default=None,ge=0)
    overhang_mm:float|None=Field(default=None,ge=0)
    text_label_gap_mm:float|None=Field(default=None,ge=0)

    @model_validator(mode='after')
    def requested_options(self):
        if (self.text_x is None)!=(self.text_y is None):
            raise ValueError('Dimension label coordinates require both text_x and text_y')
        if not any(v is not None for k,v in self.model_dump().items() if k not in {'op','shape_id','target'}):
            raise ValueError('A dimension edit requires a requested option')
        return self


class DetachDimension(Target):
    """Remove association while retaining native curves and editable label text."""
    op:Literal['dimension.detach']


DIMENSION_DETACH='dimension.detach'
DIMENSION_OPS={'dimension.create_linear','dimension.create_angular','dimension.set_options',DIMENSION_DETACH}

# The native Style enumeration is different from the legacy IVGDimension enum.
# All 21 length and four angle mappings were read back on v21.0.0.593.
LINEAR_STYLE_UNITS={'in_symbol':0,'in':1,'inches':2,'mm':3,'millimeters':4,
    'picas':5,'points':6,'ciceros':7,'didots':8,'ft_symbol':9,'ft':10,
    'yd':11,'yards':12,'mi':13,'miles':14,'cm':15,'centimeters':16,
    'm':17,'meters':18,'km':19,'kilometers':20}
ANGULAR_STYLE_UNITS={'degrees':0,'degree_symbol':1,'radians':2,'gradians':3}
STYLE_PLACEMENTS={'above':0,'below':1,'within':2}
COMMON_FIELDS=('Type','BoxedText','DistanceFromObject','DynamicText','ExtensionLinesVisible',
    'GapOnFreeExtensionVisible','HorizontalText','InnerExtensionLinesVisible','LeadingZero',
    'Overhang','Placement','Precision','Prefix','ShowUnits','Suffix','TextCentered','TextLabelGap',
    'UseDistanceFromObject','UseOverhang','UseTextLabelGap')
LINEAR_FIELDS=('AutoReverseTerminators','HorizontalText','InnerDimensionLineVisible',
    'Placement','ReverseTerminatorLength','ReverseTerminators','ShowUnits','Style','TextCentered',
    'Type','Units','UseReverseTerminatorLength')
ANGULAR_FIELDS=('Clockwise','InnerExtensionLinesVisible','ShowUnits','Units')
STYLE_FIELDS={'precision':'precision','show_units':'showUnits','boxed_text':'boxAroundText',
    'leading_zero':'showLeadingZero','prefix':'prefix','suffix':'suffix','dynamic_text':'dynamicText',
    'text_centered':'centerText','horizontal_text':'horizontalText',
    'extension_lines_visible':'showExtLines','inner_extension_lines_visible':'showInnerExtensionLines'}


def requested_style(op,kind):
    """A finite local style patch; never write document defaults or arbitrary keys."""
    wanted={field:(int(op[key]) if isinstance(op[key],bool) else op[key])
            for key,field in STYLE_FIELDS.items() if key in op}
    if 'placement'in op:wanted['textPlacement']=STYLE_PLACEMENTS[op['placement']]
    if 'style'in op:wanted['textStyle']=STYLES[op['style']]
    if 'units'in op:
        units=ANGULAR_STYLE_UNITS if kind==1 else LINEAR_STYLE_UNITS
        if op['units'] not in units:raise ValueError('Dimension unit does not match its native kind')
        wanted['angularUnits' if kind==1 else 'units']=units[op['units']]
    if 'gap_on_free_extension_visible'in op:
        wanted['hideGapOnFreeExtension']=int(not op['gap_on_free_extension_visible'])
    for key,field,use_default in (
            ('distance_from_object_mm','anchorGap','useDefaultAnchorGap'),
            ('overhang_mm','overhang','useDefaultOverhang'),
            ('text_label_gap_mm','labelGap','useDefaultLabelGap')):
        if key in op:wanted.update({field:round(op[key]*10000),use_default:0})
    if kind==1 and any(k in op for k in ('style','placement','horizontal_text')):
        raise ValueError('Linear-only dimension options were requested for an angular dimension')
    if kind==0 and 'clockwise'in op:raise ValueError('clockwise requires an angular dimension')
    return wanted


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


def apply_dimension(doc,page,geo,op,index,read_curve):
    from core.selection import selection_scope
    with selection_scope(doc):
        return _apply_dimension(doc,page,geo,op,index,read_curve)


def _apply_dimension(doc,page,geo,op,index,read_curve):
    if op['op']==DIMENSION_DETACH:
        shape=index.resolve(op.get('shape_id') or op['target'])
        root_id=str(shape.StaticID)
        proof={'label_id':str(shape.Dimension.TextShape.StaticID),
               'curve_signatures_before':{str(child.StaticID):read_curve(child.Curve,False) for child in shape.Shapes}}
        selected=doc.Application.CreateShapeRange();selected.Add(shape)
        detached=selected.BreakApartEx()
        if int(detached.Count)!=1 or str(detached.Item(1).StaticID)!=root_id or int(detached.Item(1).Type)!=7:
            raise RuntimeError('READBACK_FAILED: dimension did not become the same native curve group')
        return detached.Item(1),{'dimension_detach':proof}
    creating=op['op']!='dimension.set_options'
    if creating:
        layers=[l for l in page.Layers if not op['layer'] or str(l.Name)==op['layer']]
        layer=page.ActiveLayer if not op['layer'] else layers[0]
        point=lambda key:index.resolve(op[key]['shape_id']).SnapPoints.BBox(PORTS[op[key]['port']])
        x,y=geo.point(op['text_x'],op['text_y']);app=doc.Application
        black=app.CreateRGBColor(*op['outline_rgb']);ink=app.CreateRGBColor(*op['text_rgb'])
        if op['op']=='dimension.create_linear':
            shape=layer.CreateLinearDimension(LINEAR_TYPES[op['kind']],point('point1'),point('point2'),
                op['text_centered'],x,y,STYLES[op['style']],op['precision'],op['show_units'],LINEAR_UNITS[op['units']],
                PLACEMENTS[op['placement']],op['horizontal_text'],op['boxed_text'],op['leading_zero'],op['prefix'],op['suffix'],
                op['outline_width_mm']/geo.factor,None,black,op['font_family'],op['font_size_pt'],ink)
        else:
            shape=layer.CreateAngularDimension(point('center'),point('point1'),point('point2'),x,y,
                op['precision'],op['show_units'],ANGULAR_UNITS[op['units']],op['boxed_text'],op['leading_zero'],
                op['prefix'],op['suffix'],op['outline_width_mm']/geo.factor,None,black,op['font_family'],op['font_size_pt'],ink)
        shape.Name=op['name'] or f'agent_{shape.StaticID}'
        shape.Dimension.TextShape.Name=str(shape.Name)+' label'
    else:shape=index.resolve(op.get('shape_id') or op['target'])
    # v21 Style setters act on selected objects even when invoked through a
    # particular Shape.Style. Without this, saved dimensions silently ignore
    # edits or an unrelated selected object can receive them.
    shape.CreateSelection()
    d=shape.Dimension;kind=int(d.Type);style=shape.Style.GetProperty('dimension')
    label_format=None
    if not creating and set(op)&{'prefix','suffix','precision','units','style','show_units','leading_zero','dynamic_text'}:
        from core.appearance import resolved_native_style,TEXT_RUN_FIELDS
        span=d.TextShape.Text.Story.Characters(1,1)
        label_format=(resolved_native_style(span.ObjectStyle.GetProperty('character')),
                      {key:getattr(span,key) for key in TEXT_RUN_FIELDS[3:]},
                      span.Fill.GetCopy(),span.Outline.GetCopy())
        # Native v21 Undo regenerates replaced dimension glyphs in document
        # defaults. Record a whole-story font/size transition first, inside
        # the existing command group, so Undo finally restores every glyph.
        # Full original character attributes and paints are reapplied below.
        from core.selection import selection_scope
        with selection_scope(doc,d.TextShape):
            story=d.TextShape.Text.Story;font=str(story.Font);size=float(story.Size)
            story.Font='Arial' if font.casefold()!='arial' else 'Times New Roman'
            story.Font=font
            story.Size=size+1 if size<10 else size-.5
            story.Size=size
    for name,value in requested_style(op,kind).items():style.SetProperty(name,value)
    if 'clockwise'in op:d.Angular.Clockwise=op['clockwise']
    if creating:
        from tools.text import _set_text_font,_set_text_size
        from core.fonts import font_plan,apply_font_plan
        # The v21 dimension factory styles Latin digits but leaves a newly
        # generated CJK prefix at the document's default face/size. Reuse the
        # existing whole-story text setters after all style regeneration.
        _set_text_font(d.TextShape.Text,op['font_family'])
        _set_text_size(d.TextShape.Text,op['font_size_pt'])
        apply_font_plan(d.TextShape.Text,font_plan(op['font_family'],str(d.TextShape.Text.Story.Text)))
        d.TextShape.Text.Story.Fill.ApplyUniformFill(doc.Application.CreateRGBColor(*op['text_rgb']))
    elif label_format is not None:
        import json
        character,attributes,fill,outline=label_format;story=d.TextShape.Text.Story
        # Style-driven regeneration inserts new prefix/unit glyphs in the
        # document's defaults. Restore the original uniform character style,
        # all public run attributes and actual opaque paints on the new story.
        from core.selection import selection_scope
        with selection_scope(doc,d.TextShape):
            story.ObjectStyle.SetPropertyAsString('character',json.dumps(character,ensure_ascii=False))
            for key,value in attributes.items():
                if getattr(story,key)!=value:setattr(story,key,value)
            story.Fill.CopyAssign(fill);story.Outline.CopyAssign(outline)
        if not story.Fill.CompareWith(fill) or not story.Outline.CompareWith(outline):
            raise RuntimeError('TEXT_PAINT_PRESERVATION_FAILED: dimension label paint differs')
    if 'text_x'in op:
        # TextX/Y setters are E_NOTIMPL on v21. Moving the real native label
        # preserves the dimension and its source references. Temporarily free
        # centering, then restore the caller's native centering preference.
        centered=bool(int(style.GetProperty('centerText')))
        style.SetProperty('centerText',0);sub=d.Angular if kind else d.Linear
        x,y=geo.point(op['text_x'],op['text_y'])
        d.TextShape.Move(x-float(sub.TextX),y-float(sub.TextY))
        style.SetProperty('centerText',int(centered))
    state=read_dimension(shape,geo,read_curve)
    info={'dimension_after':state,'dimension_style_patch':requested_style(op,kind)}
    if creating:
        def descendants(owner):
            for child in owner.Shapes:
                yield str(child.StaticID)
                yield from descendants(child)
        info['created_ids']=[str(shape.StaticID),str(d.TextShape.StaticID),*descendants(shape)]
        info['dimension_text_color']=str(doc.Application.CreateRGBColor(*op['text_rgb']).ToString())
        info['dimension_outline_color']=str(doc.Application.CreateRGBColor(*op['outline_rgb']).ToString())
        info['dimension_sources']={key:str(index.resolve(op[key]['shape_id']).StaticID)
                                   for key in ('center','point1','point2') if key in op}
    return shape,info


def verify_dimension_detach(previous,current,receipt):
    """Permit only the proven dimension-to-group representation transition.

    Dimension children have detailed paths in the before snapshot. Ordinary
    groups use compact, complete native curve signatures. Capture those same
    signatures before BreakApartEx and compare them after EndCommandGroup;
    no child coordinate, control, node flag, paint or label is discarded.
    """
    from copy import deepcopy
    from core.verification import differences
    root=receipt.get('shape_id');old=previous.get(root,{});new=current.get(root,{})
    proof=receipt.get('dimension_detach',{});dimension=old.get('dimension',{})
    if (old.get('native_type')!=14 or new.get('native_type')!=7 or new.get('type')!='group'
            or 'dimension' in new or proof.get('label_id')!=dimension.get('label_id')):
        raise RuntimeError('READBACK_FAILED: detached dimension identity/association differs')
    transitioned={'type','native_type','dimension','display_curve','outline','native_styles'}
    if differences({k:v for k,v in old.items() if k not in transitioned},
                   {k:v for k,v in new.items() if k not in transitioned}):
        raise RuntimeError('READBACK_FAILED: detached dimension changed retained group geometry or metadata')
    children={key for key,value in previous.items() if root in value.get('parent_path',[])}
    if (not children or set(proof.get('curve_signatures_before',{}))!=children
            or {key for key,value in current.items() if root in value.get('parent_path',[])}!=children):
        raise RuntimeError('READBACK_FAILED: detached dimension component scope differs')
    for key in children:
        if (previous[key].get('native_type')!=3 or current[key].get('native_type')!=3
                or current[key].get('curve')!=proof['curve_signatures_before'][key]):
            raise RuntimeError('READBACK_FAILED: detached dimension curve differs')
    if (new.get('fill',{}).get('type')!=0 or new.get('outline',{}).get('type')!=0
            or new.get('outline',{}).get('width_mm')!=0):
        raise RuntimeError('READBACK_FAILED: detached dimension group has unexpected paint')
    styles=deepcopy(old.get('native_styles',{}))
    retained={'textStyle','textPlacement','units','showLeadingZero','precision','dynamicText',
              'boxAroundText','showUnits','prefix','suffix','horizontalText','centerText'}
    if dimension.get('kind')=='angular':
        retained=retained-{'textStyle','textPlacement','units','horizontalText'}|{'angularUnits'}
    styles['dimension']={k:v for k,v in styles.get('dimension',{}).items() if k in retained}
    # This root becomes a non-text group. Native Style drops its inherited
    # character defaults, sometimes whole default OpenType/fill sections.
    # Retained values must agree; the actual, separate TextShape and all its
    # glyph/run/style/paint fields remain fully protected outside this scope.
    def retained_values(original,observed):
        if not isinstance(observed,dict):return original
        if not isinstance(original,dict) or observed.keys()-original.keys():
            raise RuntimeError('READBACK_FAILED: detached group introduced a character style field')
        return {key:retained_values(original[key],value) for key,value in observed.items()}
    styles['character']=retained_values(styles.get('character',{}),new.get('native_styles',{}).get('character',{}))
    style_differences=differences(styles,new.get('native_styles',{}))
    if style_differences:
        raise RuntimeError('READBACK_FAILED: detached group changed retained native style: '+str(style_differences[:3]))
    return {root:{'type','native_type','dimension','display_curve','outline','text_style'},
            **{key:{'curve'} for key in children}}


def verify_dimension_requested(state,op,receipt):
    if state!=receipt.get('dimension_after'):raise RuntimeError('READBACK_FAILED: native dimension state changed after execution')
    kind=int(state['kind']=='angular')
    for key,value in requested_style(op,kind).items():
        if str(state['style'].get(key))!=str(value):raise RuntimeError(f'READBACK_FAILED: dimension style {key} differs')
    if 'clockwise'in op and state['specific']['Clockwise']!=op['clockwise']:
        raise RuntimeError('READBACK_FAILED: angular direction differs')
    if 'text_x'in op and state['style']['centerText']=='0':
        if any(abs(a-b)>0.00011 for a,b in zip(state['label_anchor_mm'],(op['text_x'],op['text_y']))):
            raise RuntimeError('READBACK_FAILED: native dimension label anchor differs')
    if 'dimension_sources'in receipt:
        if abs(state['outline']['Width']-op['outline_width_mm'])>.00011 or state['outline']['color']!=receipt['dimension_outline_color']:
            raise RuntimeError('READBACK_FAILED: dimension outline width/color differs')
        for key,sid in receipt['dimension_sources'].items():
            point=state['points'][key]
            if point['shape_id']!=sid or point.get('bbox_type')!=PORTS[op[key]['port']]:
                raise RuntimeError('READBACK_FAILED: native dimension source association differs')


def verify_dimension_graph(old,new,label_before,label_after,operation=None,previous=None,current=None):
    """Protect associations and unrequested local style during native reflow."""
    from core.verification import differences
    if old['kind']!=new['kind'] or old['label_id']!=new['label_id']:
        raise RuntimeError('PRESERVATION_FAILED: native dimension relationship changed')
    wanted=requested_style(operation,int(new['kind']=='angular')) if operation else {}
    changes={k for k in old['style'].keys()|new['style'].keys() if old['style'].get(k)!=new['style'].get(k)}
    if changes-wanted.keys():raise RuntimeError('PRESERVATION_FAILED: unrequested dimension style fields changed')
    if old['outline']!=new['outline']:raise RuntimeError('PRESERVATION_FAILED: dimension outline changed')
    if old['world_scale']!=new['world_scale']:raise RuntimeError('PRESERVATION_FAILED: drawing scale changed')
    projected={'precision':{'Precision'},'showUnits':{'ShowUnits'},'boxAroundText':{'BoxedText'},
        'showLeadingZero':{'LeadingZero'},'prefix':{'Prefix'},'suffix':{'Suffix'},'dynamicText':{'DynamicText'},
        'centerText':{'TextCentered'},'horizontalText':{'HorizontalText'},'showExtLines':{'ExtensionLinesVisible'},
        'showInnerExtensionLines':{'InnerExtensionLinesVisible'},'hideGapOnFreeExtension':{'GapOnFreeExtensionVisible'},
        'textPlacement':{'Placement'},'textStyle':{'Style'},'units':{'Units'},'angularUnits':{'Units'},
        'anchorGap':{'DistanceFromObject'},'useDefaultAnchorGap':{'UseDistanceFromObject'},
        'overhang':{'Overhang'},'useDefaultOverhang':{'UseOverhang'},'labelGap':{'TextLabelGap'},
        'useDefaultLabelGap':{'UseTextLabelGap'}}
    allowed=set().union(*(projected.get(k,set()) for k in wanted))
    if operation and 'clockwise'in operation:allowed.add('Clockwise')
    for section in ('common','specific'):
        changed={k for k in old[section].keys()|new[section].keys() if old[section].get(k)!=new[section].get(k)}
        if changed-allowed:raise RuntimeError('PRESERVATION_FAILED: unrequested native dimension properties changed')
    if old['native_point_getters']!=new['native_point_getters']:
        raise RuntimeError('PRESERVATION_FAILED: native dimension reference interpretation changed')
    for key,point in old['points'].items():
        if {k:v for k,v in point.items() if k!='position_mm'}!={k:v for k,v in new['points'][key].items() if k!='position_mm'}:
            raise RuntimeError('PRESERVATION_FAILED: native dimension source association changed')
        if previous is not None and current is not None:
            sid=point['shape_id']
            if sid not in previous or sid not in current:raise RuntimeError('PRESERVATION_FAILED: dimension source disappeared')
            source=current[sid];port=new['points'][key].get('bbox_type')
            if port in range(1,10) and not source.get('rotation_degrees'):
                offsets={1:(1,0),2:(.5,0),3:(0,0),4:(0,.5),5:(0,1),6:(.5,1),7:(1,1),8:(1,.5),9:(.5,.5)}
                box=source['bounds'];u,v=offsets[port];wanted_point=(box['x']+u*box['width'],box['y']+v*box['height'])
                if any(abs(a-b)>.00011 for a,b in zip(wanted_point,new['points'][key]['position_mm'])):
                    raise RuntimeError('READBACK_FAILED: dimension endpoint does not match its source bounding-box port')
    # Native regenerated numbers may change length. Uniform rich formatting
    # must remain identical; mixed formatting may only survive an exact story.
    left,right=label_format_signature(label_before.get('text_runs',[])),label_format_signature(label_after.get('text_runs',[]))
    if left!=right or len(left)>1 and label_before.get('text')!=label_after.get('text'):
        raise RuntimeError('PRESERVATION_FAILED: regenerated dimension label changed rich formatting: '+str(differences(left,right)[:3]))


def label_format_signature(rows):
    """Actual uniform glyph appearance across CJK/Latin regenerated label text.

    Raw inspection retains every script descriptor. During intentional text
    regeneration, v21 recomputes encoding and inactive font descriptors. Keep
    all actual run fields, used face version/technology, decorations, paints,
    paragraph/style features; compare those independently of inactive faces.
    """
    from copy import deepcopy
    result=[]
    for row in rows or []:
        value=deepcopy({k:v for k,v in row.items() if k not in {'Text','Start','Length'}})
        character=value.get('native_styles',{}).get('character',{})
        used=set()
        for char in row.get('Text',''):
            point=ord(char)
            used.add('farEast' if 0x3400<=point<=0x9fff or 0x20000<=point<=0x323af else
                     'RTL' if 0x590<=point<=0x8ff else 'latin')
        identities=[]
        for script in used:
            face=character.get(script,{})
            identity=tuple(face.get(key) for key in ('font','technology','version'))
            if any(v is not None for v in identity) and identity not in identities:identities.append(identity)
        if identities:value['used_font_faces']=sorted(identities,key=str)
        for script in ('latin','farEast','RTL'):
            face=character.get(script,{})
            for key in ('font','charset','technology','version','size','fontdoc'):face.pop(key,None)
        if not result or result[-1]!=value:result.append(value)
    return result


def verify_dimension_number(state,text,convert_mm):
    """Independently check dynamic decimal measurements, including drawing scale."""
    import re
    style=state['style']
    if style['dynamicText']!='1' or state['kind']=='linear' and style['textStyle']!='0':return
    prefix,suffix=style['prefix'],style['suffix']
    if not text.startswith(prefix) or suffix and not text.endswith(suffix):
        raise RuntimeError('READBACK_FAILED: dimension label prefix/suffix differs')
    body=text[len(prefix):len(text)-len(suffix) if suffix else None]
    match=re.match(r'^\s*([+-]?(?:\d+(?:[.,]\d*)?|[.,]\d+))',body)
    if not match:raise RuntimeError('READBACK_FAILED: decimal dimension value is absent')
    if state['kind']=='angular':
        key={'0':'degrees','1':'degrees','2':'radians','3':'gradians'}[style['angularUnits']]
        expected=state['measured'][key]
    else:
        # Style unit -> document physical unit, not IVGDimensionLinear.Units.
        unit={0:1,1:1,2:1,3:3,4:3,5:12,6:14,7:13,8:9,9:2,10:2,
              11:11,12:11,13:6,14:6,15:4,16:4,17:7,18:7,19:8,20:8}[int(style['units'])]
        expected=convert_mm(state['measured']['length_mm'],unit)
    actual=float(match[1].replace(',','.'));precision=int(style['precision'])
    if abs(actual-expected)>0.500001*10**(-precision)+1e-6:
        raise RuntimeError(f'READBACK_FAILED: dimension value {actual} differs from independently measured {expected}')
