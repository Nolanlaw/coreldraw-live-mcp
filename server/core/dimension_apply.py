"""Mutation and identity tracking."""
from __future__ import annotations

from .dimension_models import (
    ANGULAR_UNITS, CreateAngularDimension, CreateLinearDimension, DIMENSION_DETACH, LINEAR_TYPES,
    LINEAR_UNITS, PLACEMENTS, PORTS, STYLES, requested_style,
)
from .dimension_readback import read_dimension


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
        from core.text_edits import _set_text_font,_set_text_size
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
