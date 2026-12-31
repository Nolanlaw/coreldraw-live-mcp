"""Recover full character boundaries omitted by v21's visible-format grouping."""
from copy import deepcopy
from contextlib import contextmanager
from contextvars import ContextVar
import re
from core.style_values import TEXT_RUN_FIELDS, TEXT_ROUTING_FIELDS


_complete_styles=ContextVar('corel_complete_character_styles',default=True)


def complete_styles_enabled():return _complete_styles.get()


@contextmanager
def native_text_readback(*,complete):
    token=_complete_styles.set(complete)
    try:yield
    finally:_complete_styles.reset(token)


def _positions(text, length, markers):
    from core.fonts import utf16_boundaries
    offsets=utf16_boundaries(text)
    counts=iter(b-a for a,b in zip(offsets,offsets[1:]))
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
    return positions, controls


def _valid_chunk(found, chunk, width):
    return (isinstance(found, (tuple, list)) and len(found) == len(chunk)
            and all(isinstance(row, (tuple, list)) and len(row) == width + 2
                    and row[0] == start and row[1] == count and all(v is not None for v in row)
                    for (start, count), row in zip(chunk, found)))


def _read_attributes(positions, fields, evaluate):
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
                valid = _valid_chunk(found, chunk, len(fields))
                if valid:attributes.update((start,tuple(row[2:])) for (start,_),row in zip(chunk,found))
            except Exception:pass
    return attributes


def _raw_styles(shape, positions, evaluate):
    raw_char_styles = {}
    if evaluate is not None and hasattr(shape, '_oleobj_'):
        for style_attr in ("ObjectStyle.GetPropertyAsString('character')", "ObjectStyle.ToString"):
            style_ok = True
            for offset in range(0, len(positions), 32):
                chunk = positions[offset:offset + 32]
                expressions = [
                    f"@com.Text.Story.Characters.Item({count},{start + 1})[array(.Start,.Length,.{style_attr})]"
                    for start, count in chunk
                ]
                try:
                    found = evaluate('array(' + ','.join(expressions) + ')')
                    valid = _valid_chunk(found, chunk, 1)
                    if valid:
                        raw_char_styles.update((start, str(row[2])) for (start, _), row in zip(chunk, found))
                    else:
                        style_ok = False
                        break
                except Exception:
                    style_ok = False
                    break
            if style_ok and raw_char_styles:
                break
            raw_char_styles.clear()
    return raw_char_styles


def _clean_character(source):
    character = deepcopy(source)
    for script in ('latin','farEast','RTL'):
        face=character.get(script,{})
        if re.fullmatch('[0-9a-fA-F]{16}',str(face.get('fontdoc',''))):face.pop('fontdoc',None)
    return character


def _resolve_character(get_span, raw_char, values, segment_cache):
    obj_style = None
    if raw_char is None:
        obj_style = get_span().ObjectStyle
        if hasattr(obj_style, 'GetPropertyAsString'):
            try:
                raw_char = str(obj_style.GetPropertyAsString('character'))
            except Exception:
                raw_char = None
    cache_key = (values, raw_char) if raw_char is not None else None
    if cache_key is not None and cache_key in segment_cache:
        return deepcopy(segment_cache[cache_key])
    if obj_style is None:
        obj_style = get_span().ObjectStyle
    from core.style_values import resolved_native_style
    character = _clean_character(resolved_native_style(obj_style.GetProperty("character")))
    if cache_key is not None:
        segment_cache[cache_key] = deepcopy(character)
    return character


def complete_character_boundaries(shape,story,text,length,cuts,markers,evaluate=None,*,control_styles=None,defer_control_styles=False):
    positions, controls = _positions(text, length, markers)
    fields=TEXT_RUN_FIELDS[3:]+TEXT_ROUTING_FIELDS
    recovered={}
    if controls and not defer_control_styles:
        from core.control_style_reader import read_controls_before_bullets
        recovered=read_controls_before_bullets(shape,controls)
        if control_styles is not None:control_styles.update(recovered)
    attributes = _read_attributes(positions, fields, evaluate)
    raw_char_styles = _raw_styles(shape, positions, evaluate)
    initial_cuts = set(cuts)
    segment_cache: dict[tuple, dict] = {}
    previous=None;styles={};boundaries={0}
    for position,count in positions:
        if position in initial_cuts:
            segment_cache.clear()
        marker=markers.get(position)
        span = None
        def get_span():
            nonlocal span
            if span is None:
                span = story.Characters(position+1,count)
            return span
        values=attributes.get(position)
        if values is None:values=tuple(getattr(get_span(),key) for key in fields)
        character=None
        if marker is None or marker['kind']!='bullet':
            if position in recovered:
                character = _clean_character(recovered[position]['character'])
            else:
                character = _resolve_character(get_span, raw_char_styles.get(position), values, segment_cache)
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
