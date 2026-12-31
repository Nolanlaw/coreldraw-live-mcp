"""Text, gradient and outline edits."""
from __future__ import annotations

from .style_values import ALIGNMENTS, FONT_LINES, GRADIENTS, TEXT_FIELDS


def style_field(name):
    return {'fill':'fill','outline':'outline','transparency':'transparency',
            'character':'text_style','paragraph':'paragraph_style','frame':'text_flow','dimension':'dimension'}.get(name,'effects')


def apply_text_style(shape,op):
    from core.fonts import utf16_boundaries
    story=shape.Text.Story
    text=str(story.Text);start=op.get('start',0);end=start+op.get('count',len(text))
    if end>len(text):raise ValueError('Character range exceeds story')
    boundaries=utf16_boundaries(text)
    fields=('Font','Size','Bold','Italic','Underline','Strikethru','Position','HorizShift','VertShift','CharSpacing')
    previous=[]
    for lo,hi in zip(boundaries,boundaries[1:]):
        char=story.Characters(lo+1,hi-lo)
        previous.append({name:getattr(char,name) for name in fields})
    requested={attr:op[arg] for arg,attr in [('font_family','Font'),('font_size_pt','Size'),('bold','Bold'),*TEXT_FIELDS.items()] if arg in op}
    if 'underline'in op:requested['Underline']=FONT_LINES[op['underline']]
    if 'strikethrough'in op:requested['Strikethru']=FONT_LINES[op['strikethrough']]
    if 'position'in op:requested['Position']={'normal':0,'subscript':1,'superscript':2}[op['position']]
    if 'alignment'in op:requested['Alignment']=ALIGNMENTS[op['alignment']]
    span=story if 'start'not in op else story.Characters(boundaries[start]+1,boundaries[end]-boundaries[start])
    native_position=hasattr(shape,'_oleobj_')
    def assign_character(index,char,attr,value):
        if attr=='Position' and native_position:
            # v21 TextRange.Position rejects the documented superscript value2.
            # The public StructFontProperties setter followed by the explicit
            # SetFontPropertiesInRange applies2 and reads it back correctly.
            # A fetched struct alone is detached and does not edit the text.
            properties=shape.Application.CreateStructFontProperties()
            properties.Position=value
            shape.Text.SetFontPropertiesInRange(boundaries[index]+1,boundaries[index+1]-boundaries[index],0,properties)
        else:setattr(char,attr,value)
    for attr,value in requested.items():
        if attr=='Position' and native_position:continue
        setattr(span,attr,value)
    # The aggregate native Bold/Italic setter can affect only the first script
    # run. Apply and verify selected characters, and restore every unrequested
    # character property rather than trusting the aggregate mixed-style value.
    from core.fonts import glyph_coverage
    expected=[]
    for i,old in enumerate(previous):
        char=story.Characters(boundaries[i]+1,boundaries[i+1]-boundaries[i])
        desired=dict(old)
        if start<=i<end:desired.update(requested)
        if 'Font'in requested and start<=i<end:
            font=requested['Font']
            if op.get('fallback_font_family') and glyph_coverage(font,text[i])['missing_glyphs']:
                font=op['fallback_font_family']
            desired['Font']=font
        # The legacy position setter can materialize Arial even for an
        # otherwise undefined font struct. Apply it before restoring the
        # requested/existing font and every remaining character attribute.
        attributes=['Position',*(k for k in desired if k!='Position')] if native_position else desired
        for attr in attributes:
            value=desired[attr]
            if getattr(char,attr)!=value:assign_character(i,char,attr,value)
        expected.append(desired)
    # Verify the final state after all setters/restorations. A host property
    # coupled across characters must not pass transient per-character checks.
    for i,desired in enumerate(expected):
        char=story.Characters(boundaries[i]+1,boundaries[i+1]-boundaries[i])
        for attr,value in desired.items():
            actual=getattr(char,attr)
            equal=abs(float(actual)-float(value))<0.001 if isinstance(value,(float,int,bool)) else str(actual).casefold()==str(value).casefold()
            if not equal:
                if attr=='Italic' and value:
                    raise RuntimeError(f'FONT_STYLE_UNAVAILABLE: CorelDRAW did not apply italic to {char.Font!r}; choose a font with a supported italic face')
                raise RuntimeError(f'READBACK_FAILED: character {i}/{attr}: {value!r} != {actual!r}')
    if str(story.Text)!=text:raise RuntimeError('TEXT_FORMAT_PRESERVATION_FAILED: style edit changed text')


def color_matches(color, model, channels):
    """Match native channels in the requested model, avoiding converted getters."""
    fields = {'rgb': ('RGBRed', 'RGBGreen', 'RGBBlue'),
              'cmyk': ('CMYKCyan', 'CMYKMagenta', 'CMYKYellow', 'CMYKBlack')}[model]
    if isinstance(color, dict):
        kind = color.get('Type', color.get('model', color.get('type')))
        if kind is not None and str(kind).lower() not in (model, '5' if model == 'rgb' else '2'):
            return False
        color = color.get(model, color.get('value', [color.get(k) for k in fields]))
    return (isinstance(color, (tuple, list)) and isinstance(channels, (list, tuple))
            and len(channels) == len(fields) and list(color) == list(channels))


def read_gradient(fountain):
    """Read v21 positions and transition midpoints from individual FountainColor records."""
    colors = fountain.Colors
    stops = []
    for i in range(1, int(colors.Count) + 1):
        item = colors.Item(i) if hasattr(colors, 'Item') else colors(i)
        color = item.Color
        kind = int(color.Type)
        fields = {5: ('RGBRed', 'RGBGreen', 'RGBBlue'),
                  2: ('CMYKCyan', 'CMYKMagenta', 'CMYKYellow', 'CMYKBlack')}.get(kind, ())
        native = {'Type': kind, **{name: getattr(color, name, None) for name in fields}}
        midpoint = getattr(item, 'MidPoint', None)
        if midpoint is None:
            midpoint = getattr(fountain, 'MidPoint', None)
        stops.append({'position': float(item.Position), 'color': native, 'midpoint': midpoint})
    return {'type': int(fountain.Type), 'angle_degrees': float(fountain.Angle),
            'center_x': float(getattr(fountain, 'CenterOffsetX', 0)),
            'center_y': float(getattr(fountain, 'CenterOffsetY', 0)), 'stops': stops}


def verify_gradient(actual, op):
    kind = op.get('kind', 'linear')
    angle = actual.get('angle_degrees', actual.get('angle'))
    if (actual.get('kind', actual.get('type')) not in (kind, GRADIENTS[kind])
            or angle is None or not abs((angle - op.get('angle_degrees', 0) + 180) % 360 - 180) <= .01
            or any(not abs(actual.get(k, 0) - op.get(k, 0)) <= .01 for k in ('center_x', 'center_y'))):
        raise RuntimeError('READBACK_FAILED: gradient type, angle or center differs')
    stops = actual.get('stops', [])
    if len(stops) != len(op['stops']):
        raise RuntimeError('READBACK_FAILED: gradient stop count differs')
    for i, (stop, wanted) in enumerate(zip(stops, op['stops'])):
        midpoint = stop.get('midpoint', actual.get('midpoint', 50))
        if (stop.get('position') != wanted['position'] or midpoint != wanted.get('midpoint', op.get('midpoint', 50))
                or not color_matches(stop.get('color', stop), 'rgb', wanted['rgb'])):
            raise RuntimeError(f'READBACK_FAILED: gradient stop {i} position, midpoint or color differs')


def apply_gradient(shape,op,app):
    stops=op['stops']
    fountain=shape.Fill.ApplyFountainFill(app.CreateRGBColor(*stops[0]['rgb']),
        app.CreateRGBColor(*stops[-1]['rgb']),GRADIENTS[op['kind']],op['angle_degrees'],
        0,0,50,0,op['center_x'],op['center_y'])
    for stop in stops[1:-1]:fountain.Colors.Add(app.CreateRGBColor(*stop['rgb']),stop['position'])
    if int(fountain.Colors.Count)!=len(stops):raise RuntimeError('READBACK_FAILED: gradient stop count differs')
    verify_gradient(read_gradient(fountain), op)


def apply_outline(shape,op,geo,app):
    if op['width_mm']==0:shape.Outline.SetNoOutline();return
    outline=shape.Outline
    outline.Width=op['width_mm']/geo.factor
    outline.Color.RGBAssign(*op['rgb'])
    if 'line_caps'in op:outline.LineCaps={'butt':0,'round':1,'square':2}[op['line_caps']]
    if 'line_join'in op:outline.LineJoin={'miter':0,'round':1,'bevel':2}[op['line_join']]
    if 'dash_pattern'in op:
        pattern=op['dash_pattern']
        # v21 NumSegments counts dash/gap pairs, not flattened entries.
        outline.Style=app.CreateOutlineStyle(len(pattern)//2,tuple(pattern))
        style=outline.Style
        actual=[n for i in range(1,int(style.DashCount)+1) for n in
                (int(style.DashLength(i)),int(style.GapLength(i)))]
        if actual!=pattern:raise RuntimeError('READBACK_FAILED: native dash/gap pairs differ')
    for argument,attribute in [('start_arrow','StartArrow'),('end_arrow','EndArrow')]:
        if argument in op:
            if op[argument]>int(app.ArrowHeads.Count):raise ValueError('Arrow index exceeds installed ArrowHeads collection')
            setattr(outline,attribute,app.ArrowHeads.Item(op[argument]))
            if int(getattr(outline,attribute).Index)!=op[argument]:
                raise RuntimeError('READBACK_FAILED: native '+argument+' differs')
    if abs(float(outline.Width)*geo.factor-op['width_mm'])>0.00002:
        raise RuntimeError('READBACK_FAILED: native outline width differs')
    if [int(getattr(outline.Color,k)) for k in ('RGBRed','RGBGreen','RGBBlue')]!=list(op['rgb']):
        raise RuntimeError('READBACK_FAILED: native outline RGB differs')
    for argument,attribute,mapping in (
        ('line_caps','LineCaps',{'butt':0,'round':1,'square':2}),
        ('line_join','LineJoin',{'miter':0,'round':1,'bevel':2})):
        if argument in op and int(getattr(outline,attribute))!=mapping[op[argument]]:
            raise RuntimeError('READBACK_FAILED: native '+argument+' differs')
