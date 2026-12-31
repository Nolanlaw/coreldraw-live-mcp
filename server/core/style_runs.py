"""Paragraph fallback, boundary and run reads."""
from __future__ import annotations

import json
import re
from .style_native import read_control_range_paints
from .style_values import (
    PARAGRAPH_DISTANCES, PARAGRAPH_FIELDS, TEXT_ROUTING_FIELDS, TEXT_RUN_FIELDS, resolved_native_style,
)
from copy import deepcopy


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


def _story_spans(shape, story, enumerate_ranges, evaluate, full_text, native, defer_control_paints):
    # Native EnumRanges skips empty-paragraph carriage returns (observed after
    # deleting a frame's visible content). Read those gaps from the actual
    # story, retaining their own format, rather than dropping the separators.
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
    return spans, paragraph_ranges, marker_texts, character_styles, control_styles


def _run_fields(span, fields, evaluate, marker, paragraph_text, distance_factor):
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
    if marker is not None:
        if int(span.Length)!=1 or str(span.Text):
            raise RuntimeError('PARAGRAPH_MARKER_READBACK_FAILED: synthetic range differs')
        row['inline_marker']=deepcopy(marker)
    if paragraph_text:
        for key in PARAGRAPH_DISTANCES:row[key]=float(row[key])*distance_factor
    for key,value in row.items():
        if isinstance(value,float):row[key]=round(value,5)
    return row


def _run_styles(row, span, character_styles, control_styles, control_paints, defer_control_paints,
                shape, paragraph_text, paragraph_ranges, paragraph_defaults):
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
    native = hasattr(shape, '_oleobj_')
    spans, paragraph_ranges, marker_texts, character_styles, control_styles = _story_spans(
        shape, story, enumerate_ranges, evaluate, full_text, native, defer_control_paints
    )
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
        marker = marker_texts.get(int(span.Start))
        row = _run_fields(span, fields, evaluate, marker, paragraph_text, distance_factor)
        if hasattr(span,'_oleobj_'):
            if marker is not None and marker['kind']=='bullet':
                paragraph_style=_paragraph_fallback_style(shape,span,paragraph_text,paragraph_ranges,paragraph_defaults)
                row['native_styles']={'paragraph':paragraph_style,
                    'bullet':{key:deepcopy(paragraph_style[key]) for key in ('bulletFont','bulletFill','bulletOutline')}}
                result.append(row)
                continue
            _run_styles(row, span, character_styles, control_styles, control_paints, defer_control_paints,
                        shape, paragraph_text, paragraph_ranges, paragraph_defaults)
        result.append(row)
    if ''.join(row['Text'] for row in result)!=full_text:
        raise RuntimeError('TEXT_RUN_READBACK_FAILED: native ranges do not cover the full story')
    return result
