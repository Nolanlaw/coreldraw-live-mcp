"""Paint span, native styles and controls."""
from __future__ import annotations

import re
import json
from .style_values import resolved_native_style


def text_paint_span(shape):
    """First allocated or pending overflow glyph; Story can include other frames."""
    text=shape.Text;story=text.Story
    if not str(story.Text):return None
    if int(getattr(text,'Type',0)) in {1,3}:
        visible=text.Frame.Range
        if visible is None or int(visible.Length)<=0:
            frame=text.Frame
            if bool(getattr(frame,'IsLast',False)) and bool(getattr(text,'Overflow',False)):
                # An undersized last frame can have no Range while retaining
                # unallocated text. Its first pending glyph has its own paint,
                # which can differ from the frame's cached default style.
                from core.flow_interval import detached_interval_utf16
                frames=[text.Frames.Item(i).FrameShape for i in range(1,int(text.Frames.Count)+1)]
                start,count=detached_interval_utf16(shape,frames,str(story.Text))
                if not count:return None
            else:return None
        else:start=int(visible.Start)
    else:start=0
    span=story.Characters(start+1,1)
    # Bullet/drop-cap pseudo characters have no body text. A bullet's
    # ObjectStyle.character is invalid; its own ink is protected through the
    # paragraph bullet style, while the frame paint belongs to a real glyph.
    while not str(getattr(span,'Text',story.Text)) and int(getattr(span,'Effect',0)) in {1,2}:
        start+=int(span.Length)
        if start>=int(story.Length):return None
        span=story.Characters(start+1,1)
    return span


def _text_paints(shape, style, result):
    # Corel's text undo can materialize redundant object-level paint that was
    # previously supplied by the character style. Use that character paint as
    # the authoritative representation on text, while keeping it separately
    # protected from the remaining font/character properties.
    frame=result.get('frame')
    if isinstance(frame,dict) and int(shape.Text.Type)==0:
        columns=str(frame.get('columns','')).split(',')
        if len(columns)==2 and columns[1]=='0':
            result['frame']={**frame,'columns':'auto,0'}
    character=result.get('character')
    if hasattr(shape,'_oleobj_') and not isinstance(character,dict):character={}
    if isinstance(character,dict):
        character=dict(character)
        native_character=None
        if hasattr(shape,'_oleobj_'):
            # Frame.Style can retain RGB defaults after a middle frame is
            # duplicated even while its actual glyphs remain CMYK. Read
            # the complete first glyph paint, consistent with text_runs.
            # Root serialization alone is not a safe glyph-paint cache key.
            span=text_paint_span(shape)
            owner=span.ObjectStyle if span is not None else style
            native_character=owner.GetProperty('character')
            from core.paragraph_markers import has_inline_markers
            if has_inline_markers(shape):
                # Drop-cap creation can omit root-local character leaves
                # that Redo later materializes. Read the complete effective
                # allocated-body style on both sides; every marker and body
                # glyph remains separately protected in text_runs.
                character=resolved_native_style(native_character)
        for paint in ('fill','outline'):
            if paint in character or hasattr(shape,'_oleobj_'):
                if hasattr(shape,'_oleobj_'):
                    result[paint]=resolved_native_style(native_character.GetProperty(paint))
                else:result[paint]=character[paint]
                character.pop(paint,None)
        result['character']=character
        for script in ('latin','farEast','RTL'):
            face=character.get(script,{})
            if re.fullmatch('[0-9a-fA-F]{16}',str(face.get('fontdoc',''))):face.pop('fontdoc',None)
    if hasattr(shape,'_oleobj_'):
        span=text_paint_span(shape)
        if span is not None and str(span.Text).startswith(('\r','\n')):
            actual=read_control_range_paints(shape,[span])[0]
            for paint in ('fill','outline'):result[paint]=actual[paint]
    if 'outline'in result and hasattr(shape,'_oleobj_') and int(shape.Outline.Type)==0:
        result['outline']['width']='0'
        result['outline'].pop('color',None)


def read_native_styles(shape,paint_cache=None,*,native_kind=None,native_clone=False):
    """Read every locally overridden style, plus inherited core paint properties.

    Missing Style is tolerated only for non-COM unit-test fixtures. Native read
    failures fail inspection rather than silently removing protection coverage.
    """
    try:style=shape.Style
    except AttributeError:
        if hasattr(shape,'_oleobj_'):raise
        return None
    names=set(style.GetOverridePropertyNames() or ())|{'fill','outline','transparency'}
    kind = int(shape.Type) if native_kind is None else int(native_kind)
    if kind == 14: names.add('dimension')
    result={}
    for name in sorted(names):
        value=json.loads(str(style.GetPropertyAsString(name)))
        if value is not None and value!={}:result[name]=value
    if native_clone and kind!=6:
        # v21 clone Redo removes redundant local paint while inheriting the
        # same master paint. Resolve native leaves, never compare presence of
        # a local override as if it were a change of visible attributes.
        for name in ('fill','outline'):
            value=style.GetProperty(name)
            if value is None:raise RuntimeError('CLONE_STYLE_READBACK_FAILED: missing effective '+name)
            result[name]=resolved_native_style(value)
    if (kind != 6
            and 'outline' in result and hasattr(shape, '_oleobj_')):
        # Mesh conversion can materialize inherited outline defaults; its Undo
        # retains those local leaves. Resolve the actual native inherited values
        # on both sides, preserving every width/cap/arrow/paint property rather
        # than ignoring the outline or substituting guessed defaults.
        outline = style.GetProperty('outline')
        if outline is None:
            raise RuntimeError('STYLE_READBACK_FAILED: missing effective native outline')
        result['outline'] = resolved_native_style(outline)
    if kind==14:
        result['dimension']=resolved_native_style(style.GetProperty('dimension'))
        # Dimension label regeneration can materialize already-inherited
        # OpenType defaults as local zeros. Compare the complete effective
        # character style on both sides instead of treating local presence as
        # a font change. Actual feature values remain fully protected.
        if hasattr(shape,'_oleobj_'):
            result['character']=resolved_native_style(style.GetProperty('character'))
    if kind == 6:
        _text_paints(shape, style, result)
    return result


def update_text_font_summary(item,runs):
    """Use verified glyph agreement when v21's aggregate font cache is mixed."""
    from core.text_style_boundaries import complete_styles_enabled
    if not complete_styles_enabled() or 'text_style' not in item:return
    body=[row for row in runs if row.get('Text')]
    fonts={row.get('Font') for row in body}
    if body and len(fonts)==1 and next(iter(fonts)):
        item['text_style']['Font']=next(iter(fonts))

def read_control_range_paints(shape,spans):
    """Resolve empty-paragraph paints through actual native Fill/Outline copies.

    v21 ObjectStyle returns the empty frame's RGB defaults for a lone CR even
    when Range.Fill and newly inserted glyphs are CMYK. CopyAssign into an
    owned scratch shape exposes the actual paint and outline values. Uniform
    fills retain only source-backed ink: CopyAssign does not copy the scratch
    object's dormant secondary color. The source is never edited or saved.
    """
    spans=list(spans)
    if not spans:return []
    app=shape.Application;active=app.ActiveDocument;page=active.ActivePage
    scratch=None;target=None;result=[]
    def color(value):
        kind=int(value.Type)
        names=('Type','Name')+(('RGBRed','RGBGreen','RGBBlue') if kind==5 else
              ('CMYKCyan','CMYKMagenta','CMYKYellow','CMYKBlack') if kind==2 else ())
        return {name:getattr(value,name) for name in names}
    try:
        scratch=app.CreateDocument();scratch.Unit=shape.Page.Parent.Parent.Unit
        for span in spans:
            if int(span.Fill.Type) not in {0,1}:
                raise RuntimeError('CONTROL_PAINT_READBACK_UNSUPPORTED: complex empty-paragraph paint needs resource-aware verification')
            target=scratch.ActiveLayer.CreateRectangle(0,2,2,0)
            target.Fill.ApplyNoFill();target.Outline.SetNoOutline()
            target.Fill.CopyAssign(span.Fill);target.Outline.CopyAssign(span.Outline)
            style=target.Style
            materialized_fill=resolved_native_style(style.GetProperty('fill'))
            if int(span.Fill.Type)==1:
                # Uniform Fill.CopyAssign copies the source ink, not the
                # rectangle's dormant secondary color. Native v21 probes
                # retained both magenta and cyan sentinels on the destination
                # while CompareWith(source) was true. This field belongs to
                # our scratch rectangle and must not be reported as source ink.
                materialized_fill.pop('secondaryColor',None)
            result.append({'fill':materialized_fill,
                'outline':resolved_native_style(style.GetProperty('outline')),
                'basic':{'fill':{'type':int(target.Fill.Type),'color':color(target.Fill.UniformColor)},
                         'outline':{'type':int(target.Outline.Type),'width_native':float(target.Outline.Width),
                                    'color':color(target.Outline.Color)}}})
        return result
    finally:
        target=None
        if scratch is not None:scratch.Dirty=False;scratch.Close()
        active.Activate();page.Activate()
