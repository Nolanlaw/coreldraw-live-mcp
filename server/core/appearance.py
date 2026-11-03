"""Native appearance readback and bounded style edits, using installed v21 APIs."""
from __future__ import annotations
import json
import re
from copy import deepcopy

FONT_LINES={'none':0,'single':1,'double':5}  # cdrFontLine in installed v21 TLB
ALIGNMENTS={'left':1,'right':2,'center':3,'justify':4,'force_justify':5}
GRADIENTS={'linear':1,'radial':2,'conical':3,'square':4}
BLENDS={'normal':0,'multiply':9,'screen':28,'overlay':29,'difference':24,'darken':12,'lighten':11}
TEXT_FIELDS={'italic':'Italic','character_spacing':'CharSpacing','word_spacing':'WordSpacing','line_spacing':'LineSpacing',
             'horizontal_shift':'HorizShift','vertical_shift':'VertShift'}


def read_text_overflow(shape):
    """Frame overflow is false for artistic text; failed frame reads stay unknown."""
    try:kind=shape.Text.Type
    except Exception:kind=None
    # v21 cdrArtisticText=0 / cdrArtisticFittedText=2 have no paragraph
    # frame; Text.Overflow raises there. Match the native CQL reader's exact
    # type distinction instead of reporting the direct reader as unknown.
    if isinstance(kind,int) and not isinstance(kind,bool) and kind in (0,2):return False
    try:
        value=shape.Text.Overflow
    except Exception:
        return None
    if isinstance(value,bool):return value
    if isinstance(value,int) and value in (0,1,-1):return bool(value)
    return None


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
                from core.text_flow import detached_interval_utf16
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
    if (int(shape.Type) if native_kind is None else int(native_kind))==14:names.add('dimension')
    result={}
    for name in sorted(names):
        value=json.loads(str(style.GetPropertyAsString(name)))
        if value is not None and value!={}:result[name]=value
    if native_clone and (int(shape.Type) if native_kind is None else int(native_kind))!=6:
        # v21 clone Redo removes redundant local paint while inheriting the
        # same master paint. Resolve native leaves, never compare presence of
        # a local override as if it were a change of visible attributes.
        for name in ('fill','outline'):
            value=style.GetProperty(name)
            if value is None:raise RuntimeError('CLONE_STYLE_READBACK_FAILED: missing effective '+name)
            result[name]=resolved_native_style(value)
    if ((int(shape.Type) if native_kind is None else int(native_kind)) != 6
            and 'outline' in result and hasattr(shape, '_oleobj_')):
        # Mesh conversion can materialize inherited outline defaults; its Undo
        # retains those local leaves. Resolve the actual native inherited values
        # on both sides, preserving every width/cap/arrow/paint property rather
        # than ignoring the outline or substituting guessed defaults.
        outline = style.GetProperty('outline')
        if outline is None:
            raise RuntimeError('STYLE_READBACK_FAILED: missing effective native outline')
        result['outline'] = resolved_native_style(outline)
    if (int(shape.Type) if native_kind is None else int(native_kind))==14:
        result['dimension']=resolved_native_style(style.GetProperty('dimension'))
        # Dimension label regeneration can materialize already-inherited
        # OpenType defaults as local zeros. Compare the complete effective
        # character style on both sides instead of treating local presence as
        # a font change. Actual feature values remain fully protected.
        if hasattr(shape,'_oleobj_'):
            result['character']=resolved_native_style(style.GetProperty('character'))
    # Corel's text undo can materialize redundant object-level paint that was
    # previously supplied by the character style. Use that character paint as
    # the authoritative representation on text, while keeping it separately
    # protected from the remaining font/character properties.
    if (int(shape.Type) if native_kind is None else int(native_kind))==6:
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
                story=shape.Text.Story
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
    return result


TEXT_RUN_FIELDS=('Start','Length','Text','Font','Size','Bold','Italic','Underline',
                 'Strikethru','Position','HorizShift','VertShift','CharSpacing')
TEXT_ROUTING_FIELDS=('CharSet','LanguageID','RangeKerning','CharAngle')


def update_text_font_summary(item,runs):
    """Use verified glyph agreement when v21's aggregate font cache is mixed."""
    from core.text_style_boundaries import complete_styles_enabled
    if not complete_styles_enabled() or 'text_style' not in item:return
    body=[row for row in runs if row.get('Text')]
    fonts={row.get('Font') for row in body}
    if body and len(fonts)==1 and next(iter(fonts)):
        item['text_style']['Font']=next(iter(fonts))

PARAGRAPH_FIELDS=('Alignment','FirstLineIndent','LeftIndent','RightIndent',
    'WordSpacing','MinWordSpacing','MaxWordSpacing','MaxCharSpacing',
    'LineSpacing','LineSpacingType','ParaSpacingBefore','ParaSpacingAfter',
    'AutoHyphenate','HyphenHotZone','HyphenMinCharsAfter','HyphenMinCharsBefore',
    'HyphenMinWordLength','HyphenateAllCapWords','HyphenateCapitals','Effect',
    'BulletFont','BulletSize','BulletSymbol','BulletBaselineShift',
    'BulletHorizontalPosition','BulletHangingIndent','DropCapDistanceFromText',
    'DropCapHangingIndent','DropCapLinesDropped')
PARAGRAPH_DISTANCES=('FirstLineIndent','LeftIndent','RightIndent','HyphenHotZone',
                     'BulletHorizontalPosition','DropCapDistanceFromText')


def resolved_native_style(style):
    """Read inherited native leaves as well as local overrides.

    ToString on a range omits inherited character paint and OpenType values.
    Nested styles need the same resolution; their serialization alone also
    contains only locally supplied leaves. No style is edited while reading.
    """
    if hasattr(style,'_oleobj_'):
        from core.connection import get_connection
        from core.native_style_reader import read_native_style
        value=read_native_style(style,get_connection())
        if value is not None:return value
    return _resolved_native_style_reference(style)


def _resolved_native_style_reference(style):
    result={}
    for name in style.GetAllPropertyNames():
        value=json.loads(str(style.GetPropertyAsString(name)))
        if isinstance(value,dict):
            value=_resolved_native_style_reference(style.GetProperty(name))
        result[name]=value
    return result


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


def _paragraph_fallback_style(shape,span,paragraph_text,paragraph_ranges,cache):
    """Resolve a glyph's owning paragraph, never another paragraph's cache."""
    owner=shape.Style;key=None
    if paragraph_text:
        start=int(span.Start);end=start+int(span.Length)
        matches=[(lo,paragraph) for lo,hi,paragraph in paragraph_ranges if lo<=start<hi and end<=hi]
        if len(matches)!=1:
            raise RuntimeError('TEXT_RUN_READBACK_FAILED: glyph range has no unique owning paragraph')
        key,paragraph=matches[0];owner=paragraph.ObjectStyle
    if key not in cache:
        if paragraph_text and hasattr(owner,'GetPropertyAsString') and json.loads(str(owner.GetPropertyAsString('paragraph'))) is None:
            # Both an active drop cap and its restored first letter can own
            # only a character style. Find an actual paragraph style on a body
            # range inside this paragraph; never use another paragraph's cache.
            try:enumerate_ranges=shape.Text.Story.EnumRanges
            except AttributeError:
                if hasattr(shape,'_oleobj_'):raise
                enumerate_ranges=lambda:()
            owner=None
            for candidate in enumerate_ranges():
                lo=int(candidate.Start);hi=lo+int(candidate.Length)
                if not (key<=lo<hi<=int(paragraph.Start)+int(paragraph.Length)) or not str(candidate.Text):continue
                candidate_style=candidate.ObjectStyle
                if json.loads(str(candidate_style.GetPropertyAsString('paragraph'))) is not None:
                    owner=candidate_style;break
            if owner is None and key==0 and json.loads(str(shape.Style.GetPropertyAsString('paragraph'))) is not None:
                # Removing the first drop cap can restore a paragraph that
                # inherits its entire style from the text object's root.
                # That root belongs to paragraph zero only; later paragraphs
                # still require their own native style owner.
                owner=shape.Style
            if owner is None:raise RuntimeError('TEXT_RUN_READBACK_FAILED: missing effective paragraph style on its native body')
        value=owner.GetProperty('paragraph')
        if value is None:raise RuntimeError('TEXT_RUN_READBACK_FAILED: missing effective paragraph style')
        cache[key]=resolved_native_style(value)
    return deepcopy(cache[key])


def read_text_runs(shape,*,native_kind=None,defer_control_paints=False):
    """Read native ranges with complete character and paragraph boundaries."""
    if (int(shape.Type) if native_kind is None else int(native_kind))!=6:return None
    try:
        story=shape.Text.Story
        enumerate_ranges=story.EnumRanges
    except AttributeError:
        if hasattr(shape,'_oleobj_'):raise
        return None
    result=[]
    evaluate=getattr(shape,'Evaluate',None)
    full_text=str(story.Text)
    # Native EnumRanges skips empty-paragraph carriage returns (observed after
    # deleting a frame's visible content). Read those gaps from the actual
    # story, retaining their own format, rather than dropping the separators.
    native=hasattr(shape,'_oleobj_')
    length=int(story.Length) if native else len(full_text.encode('utf-16-le'))//2
    spans=[];cursor=0
    for span in enumerate_ranges():
        start,count=int(span.Start),int(span.Length)
        if count==0 and not str(span.Text):continue
        if start<cursor or count<0 or start+count>length:
            raise RuntimeError('TEXT_RUN_READBACK_FAILED: overlapping or invalid native ranges')
        if start>cursor:spans.append(story.Characters(cursor+1,start-cursor))
        spans.append(span);cursor=start+count
    if cursor<length:spans.append(story.Characters(cursor+1,length-cursor))
    paragraph_ranges=[]
    marker_texts={}
    character_styles={}
    control_styles={}
    if native:
        # EnumRanges groups character formatting and can cross paragraph
        # boundaries, especially after deleting into an empty paragraph. A
        # mixed aggregate Alignment is not the format of each paragraph.
        cuts={0,length}
        for span in spans:cuts.update((int(span.Start),int(span.Start)+int(span.Length)))
        paragraphs=story.Paragraphs
        for i in range(1,int(paragraphs.Count)+1):
            paragraph=paragraphs.Item(i)
            lo=int(paragraph.Start);hi=lo+int(paragraph.Length)
            cuts.update((lo,hi));paragraph_ranges.append((lo,hi,paragraph))
            if int(paragraph.Effect) in {1,2}:cuts.add(lo+1)
        if any(i<0 or i>length for i in cuts):
            raise RuntimeError('TEXT_RUN_READBACK_FAILED: paragraph boundaries exceed the native story')
        ordered=sorted(cuts)
        spans=[story.Characters(a+1,b-a) for a,b in zip(ordered,ordered[1:]) if b>a]
        from core.paragraph_markers import read_marker_texts
        marker_texts=read_marker_texts(shape,paragraph_ranges)
        if marker_texts:
            # The bound source selection render materializes v21's lazy drop-cap
            # child. Ranges obtained beforehand can retain its placeholder style.
            # Rebind the same verified story intervals; never record that stale
            # style as the actual glyph's font or paint (native40a1ba65).
            story=shape.Text.Story
            if int(story.Length)!=length or str(story.Text)!=full_text:
                raise RuntimeError('PARAGRAPH_MARKER_READBACK_FAILED: native copy changed source text')
            refreshed=[];paragraphs=story.Paragraphs
            for i in range(1,int(paragraphs.Count)+1):
                paragraph=paragraphs.Item(i);lo=int(paragraph.Start)
                refreshed.append((lo,lo+int(paragraph.Length),paragraph))
            if [(a,b) for a,b,_ in refreshed]!=[(a,b) for a,b,_ in paragraph_ranges]:
                raise RuntimeError('PARAGRAPH_MARKER_READBACK_FAILED: native copy changed source paragraph boundaries')
            paragraph_ranges=refreshed
            spans=[story.Characters(a+1,b-a) for a,b in zip(ordered,ordered[1:]) if b>a]
        from core.text_style_boundaries import complete_character_boundaries,complete_styles_enabled
        if complete_styles_enabled():
            cuts,character_styles=complete_character_boundaries(shape,story,full_text,length,cuts,marker_texts,evaluate,
                control_styles=control_styles,defer_control_styles=defer_control_paints)
            ordered=sorted(cuts)
            spans=[story.Characters(a+1,b-a) for a,b in zip(ordered,ordered[1:]) if b>a]
    paragraph_text=native and int(shape.Text.Type) in {1,3}
    fields=TEXT_RUN_FIELDS+PARAGRAPH_FIELDS if paragraph_text else TEXT_RUN_FIELDS
    if native:fields+=TEXT_ROUTING_FIELDS
    distance_factor=1.0
    if paragraph_text:
        from core.coordinates import PageGeometry
        page=shape.Page;distance_factor=PageGeometry.read(page.Parent.Parent,page).factor
    paragraph_defaults={}
    controls=[span for span in spans if str(span.Text) and not str(span.Text).strip('\r\n')] if native and not defer_control_paints else []
    control_paints=iter(read_control_range_paints(shape,controls))
    for span in spans:
        row=None
        if evaluate is not None:
            start,count=int(span.Start),int(span.Length)
            if count>0:
                # v21's CQL COM property indexer reverses the two optional Item
                # arguments. Verify native Start/Length before trusting the
                # batch; other hosts or unsupported ranges retain full reads.
                query=f'@com.Text.Story.Characters.Item({count},{start+1})[array('+','.join('.'+k for k in fields)+')]'
                try:
                    values=evaluate(query)
                    if (isinstance(values,(tuple,list)) and len(values)==len(fields)
                            and values[0]==start and values[1]==count and all(v is not None for v in values)):
                        row=dict(zip(fields,values))
                except Exception:pass
        if row is None:row={key:getattr(span,key) for key in fields}
        marker=marker_texts.get(int(span.Start))
        if marker is not None:
            if int(span.Length)!=1 or str(span.Text):
                raise RuntimeError('PARAGRAPH_MARKER_READBACK_FAILED: synthetic range differs')
            row['inline_marker']=deepcopy(marker)
        if paragraph_text:
            for key in PARAGRAPH_DISTANCES:row[key]=float(row[key])*distance_factor
        for key,value in row.items():
            if isinstance(value,float):row[key]=round(value,5)
        if hasattr(span,'_oleobj_'):
            if marker is not None and marker['kind']=='bullet':
                paragraph_style=_paragraph_fallback_style(shape,span,paragraph_text,paragraph_ranges,paragraph_defaults)
                row['native_styles']={'paragraph':paragraph_style,
                    'bullet':{key:deepcopy(paragraph_style[key]) for key in ('bulletFont','bulletFill','bulletOutline')}}
                result.append(row)
                continue
            style=span.ObjectStyle if int(span.Start) not in control_styles else None
            row['native_styles']=(deepcopy(control_styles[int(span.Start)]) if style is None else json.loads(str(style.ToString())))
            # Frame layout belongs to the actual frame, not to a glyph range.
            # CopyAttributes can materialize frame properties on a range even
            # when the real frame is unchanged. It is read in text_flow instead.
            row['native_styles'].pop('frame',None)
            row['native_styles']['character']=(deepcopy(character_styles[int(span.Start)]) if character_styles
                else resolved_native_style(style.GetProperty('character')))
            for script in ('latin','farEast','RTL'):
                face=row['native_styles']['character'].get(script,{})
                # Corel materializes this 64-bit font-document reference on
                # save/load. It is an opaque runtime binding, not font bytes.
                if re.fullmatch('[0-9a-fA-F]{16}',str(face.get('fontdoc',''))):face.pop('fontdoc',None)
            if row['Text'] and not row['Text'].strip('\r\n') and not defer_control_paints:
                paints=next(control_paints)
                for key in ('fill','outline'):row['native_styles']['character'][key]=paints[key]
            if int(span.Outline.Type)==0:
                # A disabled outline has no ink. v21 returns CSINVALID on the
                # actual empty-range interface and a synthesized RGB/CMYK
                # default from ObjectStyle. Keep its other native parameters,
                # but do not invent a color or a visible default stroke.
                outline=row['native_styles']['character']['outline']
                outline['width']='0';outline.pop('color',None)
            # A separator's ObjectStyle can describe the following paragraph
            # after a bullet is removed, even while its native indent getters
            # still correctly belong to the preceding paragraph. Resolve its
            # actual owning paragraph rather than that neighboring cache.
            control=bool(row['Text']) and not row['Text'].strip('\r\n')
            if style is None or control or json.loads(str(style.GetPropertyAsString('paragraph'))) is None:
                row['native_styles']['paragraph']=_paragraph_fallback_style(
                    shape,span,paragraph_text,paragraph_ranges,paragraph_defaults)
            else:row['native_styles']['paragraph']=resolved_native_style(style.GetProperty('paragraph'))
            # A range without a local paragraph object inherits an object
            # default whose serialized justify can differ from the actual
            # paragraph Alignment. The explicit native getter above is the
            # authoritative value and remains protected on every paragraph.
            if 'Alignment'in row:row['native_styles']['paragraph'].pop('justify',None)
        result.append(row)
    if ''.join(row['Text'] for row in result)!=full_text:
        raise RuntimeError('TEXT_RUN_READBACK_FAILED: native ranges do not cover the full story')
    return result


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


def apply_gradient(shape,op,app):
    stops=op['stops']
    fountain=shape.Fill.ApplyFountainFill(app.CreateRGBColor(*stops[0]['rgb']),
        app.CreateRGBColor(*stops[-1]['rgb']),GRADIENTS[op['kind']],op['angle_degrees'],
        0,0,50,0,op['center_x'],op['center_y'])
    for stop in stops[1:-1]:fountain.Colors.Add(app.CreateRGBColor(*stop['rgb']),stop['position'])
    if int(fountain.Colors.Count)!=len(stops):raise RuntimeError('READBACK_FAILED: gradient stop count differs')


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
