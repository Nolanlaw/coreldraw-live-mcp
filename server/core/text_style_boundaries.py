"""Recover full character boundaries omitted by v21's visible-format grouping."""
from copy import deepcopy
from contextlib import contextmanager
from contextvars import ContextVar
import re


_complete_styles=ContextVar('corel_complete_character_styles',default=True)


def complete_styles_enabled():return _complete_styles.get()


@contextmanager
def native_text_readback(*,complete):
    token=_complete_styles.set(complete)
    try:yield
    finally:_complete_styles.reset(token)


def complete_character_boundaries(shape,story,text,length,cuts,markers,evaluate=None,*,control_styles=None,defer_control_styles=False):
    from core.appearance import resolved_native_style,TEXT_RUN_FIELDS,TEXT_ROUTING_FIELDS
    from core.fonts import utf16_boundaries
    offsets=utf16_boundaries(text)
    counts=iter(b-a for a,b in zip(offsets,offsets[1:]))
    fields=TEXT_RUN_FIELDS[3:]+TEXT_ROUTING_FIELDS
    positions=[];position=0;characters=iter(text);controls=[]
    while position<length:
        count=1 if position in markers else next(counts,None)
        if count is None or position+count>length:
            raise RuntimeError('TEXT_RUN_READBACK_FAILED: marker-aware character length differs')
        char='' if position in markers else next(characters)
        if char in {'\r','\n'} and markers.get(position+1,{}).get('kind')=='bullet':controls.append(position)
        positions.append((position,count));position+=count
    if next(counts,None) is not None:
        raise RuntimeError('TEXT_RUN_READBACK_FAILED: native story omits Unicode scalars')
    recovered={}
    if controls and not defer_control_styles:
        from core.control_style_reader import read_controls_before_bullets
        recovered=read_controls_before_bullets(shape,controls)
        if control_styles is not None:control_styles.update(recovered)
    # Fixed CQL arrays amortize the cross-process expression call. Every nested
    # result retains independently checked Start/Length; a rejected/malformed
    # chunk falls back to the same complete direct character reads.
    attributes={}
    if evaluate is not None:
        for offset in range(0,len(positions),32):
            chunk=positions[offset:offset+32]
            expressions=[f'@com.Text.Story.Characters.Item({count},{start+1})[array(.Start,.Length,'+
                ','.join('.'+k for k in fields)+')]' for start,count in chunk]
            try:
                found=evaluate('array('+','.join(expressions)+')')
                valid=(isinstance(found,(tuple,list)) and len(found)==len(chunk) and all(
                    isinstance(row,(tuple,list)) and len(row)==len(fields)+2
                    and row[0]==start and row[1]==count and all(value is not None for value in row)
                    for (start,count),row in zip(chunk,found)))
                if valid:attributes.update((start,tuple(row[2:])) for (start,_),row in zip(chunk,found))
            except Exception:pass
    previous=None;styles={};boundaries={0}
    for position,count in positions:
        marker=markers.get(position)
        span=story.Characters(position+1,count)
        values=attributes.get(position)
        if values is None:values=tuple(getattr(span,key) for key in fields)
        character=None
        if marker is None or marker['kind']!='bullet':
            character=deepcopy(recovered[position]['character'] if position in recovered
                else resolved_native_style(span.ObjectStyle.GetProperty('character')))
            for script in ('latin','farEast','RTL'):
                face=character.get(script,{})
                if re.fullmatch('[0-9a-fA-F]{16}',str(face.get('fontdoc',''))):face.pop('fontdoc',None)
        key=(values,character)
        # EnumRanges merges equal active Latin formatting even when the first
        # glyph retains different inactive RTL/East-Asian font attributes. Its
        # aggregate ObjectStyle then describes just that first glyph. Compare
        # every actual Unicode scalar, preserving all native style leaves.
        if position in cuts or key!=previous:
            cuts.add(position);styles[position]=character
        previous=key;boundaries.add(position+count)
    if not cuts.issubset(boundaries):
        raise RuntimeError('TEXT_RUN_READBACK_FAILED: native ranges split a Unicode scalar')
    return cuts,styles
