"""Link, trim, copy and unlink."""
from __future__ import annotations
from typing import Any
from core.flow_interval import _get_shape_id, detached_interval_utf16
from core.flow_runs import _utf16_slice, slice_runs, rich_text_difference
from core.flow_frames import _normalize_op, read_frame_properties, read_text_flow_state
from core.flow_preflight import preflight_link_frames, preflight_unlink_frame
from core.flow_proofs import verify_link_frames, verify_unlink_frame


def apply_link_frames(
    source_shape: Any,
    target_shape: Any,
    op: Any = None,
    doc: Any = None,
    geo: Any = None,
    read_story: Any = None,
    read_runs: Any = None,
) -> dict[str, Any]:
    """Preflight, execute native Text.Frame.LinkTo(target_shape), read back and verify."""
    preflight = preflight_link_frames(source_shape, target_shape, op=op, doc=doc)
    before = read_text_flow_state(source_shape, read_story=read_story, read_runs=read_runs)

    # Native link execution
    source_frame = source_shape.Text.Frame
    source_frame.LinkTo(target_shape)

    after = read_text_flow_state(source_shape, read_story=read_story, read_runs=read_runs)
    verify_link_frames(before, after, op={**_normalize_op(op),'target_shape_id':_get_shape_id(target_shape)})

    return {
        "op": "text.link_frames",
        "source_shape_id": before["shape_id"],
        "target_shape_id": _get_shape_id(target_shape),
        "before_chain_length": before["chain_length"],
        "after_chain_length": after["chain_length"],
        "before_chain_shape_ids": before["chain_shape_ids"],
        "chain_shape_ids": after["chain_shape_ids"],
        "overflow": after["overflow"],
        "story_text": after["story_text"],
        "story_text_preserved": True,
        "flow_participant_ids": after['chain_shape_ids'],
    }


def _trim_independent_frame_copy(detached,original,start,count):
    """v21 duplicates an empty frame as the whole story; trim only an independent copy."""
    story=detached.Text.Story
    if int(detached.Text.Frames.Count)!=1 or str(story.Text)!=original:
        raise RuntimeError('TEXT_PRESERVATION_FAILED: unexpected empty-frame duplicate or shared story')
    length=len(original.encode('utf-16-le'))//2
    if not 0<=start<=start+count<=length:raise ValueError('Invalid detached text interval')
    if start+count<length:story.Characters(start+count+1,length-start-count).Delete()
    if start:story.Characters(1,start).Delete()
    if str(detached.Text.Story.Text)!=_utf16_slice(original,start,start+count):
        raise RuntimeError('TEXT_PRESERVATION_FAILED: independent frame copy retained the wrong interval')


def _capture_controls(shape, wanted, expected, start, count):
    from core.appearance import TEXT_RUN_FIELDS, PARAGRAPH_FIELDS
    control_paints=[]
    # A newly empty initial paragraph inherits the destination frame's default
    # RGB paint in v21. Preserve its original native CMYK/spot/complex paint
    # objects before deleting anything; a visual black equivalence is unsafe.
    source_story=shape.Text.Story;offset=0;previous=''
    for char in wanted:
        if char in '\r\n' and (offset==0 or previous in '\r\n'):
            original_offset=offset if offset<start else offset+count
            native_char=source_story.Characters(original_offset+1,1)
            control_paints.append((offset,native_char.Fill.GetCopy(),native_char.Outline.GetCopy()))
        offset+=len(char.encode('utf-16-le'))//2;previous=char
    detached_controls=[]
    for offset,char in enumerate(expected):
        if char not in '\r\n':break
        source=source_story.Characters(start+offset+1,1)
        attributes={key:getattr(source,key) for key in dict.fromkeys((*TEXT_RUN_FIELDS[3:],*PARAGRAPH_FIELDS))}
        detached_controls.append((offset,source.Fill.GetCopy(),source.Outline.GetCopy(),attributes))
    return control_paints, detached_controls


def _duplicate_frame(shape, original, expected, start, count, detached_controls):
    native_position=(float(shape.LeftX),float(shape.BottomY)) if hasattr(shape,'_oleobj_') else None
    detached=shape.Duplicate(0,0)
    cleared_empty_copy=False;trimmed_copy=False;detached_verified_paints=set()
    if str(detached.Text.Story.Text)!=expected:
        _trim_independent_frame_copy(detached,original,start,count)
        trimmed_copy=True;cleared_empty_copy=count==0
        for offset,fill,outline,attributes in detached_controls:
            target=detached.Text.Story.Characters(offset+1,1)
            target.Fill.CopyAssign(fill);target.Outline.CopyAssign(outline)
            if not target.Fill.CompareWith(fill) or not target.Outline.CompareWith(outline):
                raise RuntimeError('TEXT_PAINT_PRESERVATION_FAILED: detached control paint differs')
            for key,value in attributes.items():
                if getattr(target,key)!=value:setattr(target,key,value)
            detached_verified_paints.add(offset)
        if native_position is not None:
            # v21 clearing an empty-frame duplicate changes LeftX by a font
            # side-bearing offset. Restore the original native frame anchor.
            from core.constants import cdr
            detached.SetPositionEx(cdr('cdrBottomLeft'),*native_position)
    if str(detached.Text.Story.Text)!=expected:
        raise RuntimeError('TEXT_PRESERVATION_FAILED: native duplicate changed the detached text')
    return detached, cleared_empty_copy, trimmed_copy, detached_verified_paints


def _restore_paragraphs(peers, control_paints, wanted_runs):
    restored_empty_paragraphs=[]
    verified_control_paints=set()
    if peers:
        story=peers[0].Text.Story
        for offset,fill,outline in control_paints:
            native_char=story.Characters(offset+1,1)
            native_char.Fill.CopyAssign(fill);native_char.Outline.CopyAssign(outline)
            if not bool(native_char.Fill.CompareWith(fill)) or not bool(native_char.Outline.CompareWith(outline)):
                raise RuntimeError('TEXT_PAINT_PRESERVATION_FAILED: native control-range paint differs from the saved originals')
            verified_control_paints.add(offset)
            restored_empty_paragraphs.append({'start':offset,'count':1,'native_paint_restored':True})
        for row in wanted_runs:
            if row['Text'] and not row['Text'].strip('\r\n') and 'Alignment'in row:
                empty=story.Characters(row['Start']+1,row['Length'])
                # Deleting a partial first paragraph resets its retained lone
                # paragraph mark to left alignment. Restore the original
                # paragraph through its public range setter, not Style.Assign
                # or CopyAttributes, which can change the entire story.
                if int(empty.Alignment)!=int(row['Alignment']):
                    empty.Alignment=row['Alignment']
                    restored_empty_paragraphs.append({'start':row['Start'],'count':row['Length'],
                                                      'alignment':row['Alignment']})
    return restored_empty_paragraphs, verified_control_paints


def apply_unlink_frame(shape,op=None,doc=None,geo=None,read_story=None,read_runs=None):
    """Detach an editable frame with exact text allocation and a native replacement.

    v21 UnLink/Redo can corrupt stories and crash. Duplicate preserves the native
    frame; rich attributes are copied before removing its text and original
    frame. The final frame carries overflow too. Other frames reflow the rest.
    The replacement identity is explicit in the receipt and verified by caller.
    """
    from core.appearance import read_text_runs
    read_runs=read_runs or (lambda item:read_text_runs(item,defer_control_paints=True))
    preflight_unlink_frame(shape,op=op,doc=doc)
    before=read_text_flow_state(shape,read_story=read_story,read_runs=read_runs)
    old_id=_get_shape_id(shape)
    frames=[shape.Text.Frames.Item(i).FrameShape for i in range(1,int(shape.Text.Frames.Count)+1)]
    for frame_shape in frames:
        if bool(frame_shape.Locked) or not bool(frame_shape.Layer.Editable):
            raise ValueError('LOCKED_SHAPE: a linked frame or its layer is locked')
    peers=[s for s in frames if _get_shape_id(s)!=old_id]
    original=str(shape.Text.Story.Text);length=len(original.encode('utf-16-le'))//2
    start,count=detached_interval_utf16(shape,frames,original)
    expected=_utf16_slice(original,start,start+count)
    wanted=_utf16_slice(original,0,start)+_utf16_slice(original,start+count,length)
    control_paints, detached_controls = _capture_controls(shape, wanted, expected, start, count)
    original_runs=read_runs(shape)
    detached, cleared_empty_copy, trimmed_copy, detached_verified_paints = _duplicate_frame(
        shape, original, expected, start, count, detached_controls)
    # Duplicate already preserves the complete visible range. CopyAttributes
    # changes inherited dormant bullet paints in v21, so do not reapply it.
    # Verify full resolved native attributes rather than assuming duplication
    # is correct or rebuilding selected font fields.
    detached_runs=read_runs(detached)
    difference=rich_text_difference(slice_runs(original_runs,start,start+count),slice_runs(detached_runs,0,count),
                                   verified_control_paints=detached_verified_paints)
    if difference is not None:
        raise RuntimeError('TEXT_FORMAT_PRESERVATION_FAILED: detached rich text differs: '+str(difference))
    if read_frame_properties(shape)!=read_frame_properties(detached):
        raise RuntimeError('TEXT_FRAME_PRESERVATION_FAILED: detached frame layout or paint differs')
    if count:shape.Text.Story.Characters(start+1,count).Delete()
    detached.Name=shape.Name;detached.OrderFrontOf(shape);shape.Delete()
    wanted_runs=slice_runs(original_runs,0,start)
    wanted_runs.extend({**r,'Start':r['Start']+start} for r in slice_runs(original_runs,start+count,length))
    wanted_runs=slice_runs(wanted_runs,0,length-count)
    restored_empty_paragraphs, verified_control_paints = _restore_paragraphs(peers, control_paints, wanted_runs)
    remaining_ids=[_get_shape_id(s) for s in peers]
    for peer in peers:
        actual=read_text_flow_state(peer,read_story=read_story,read_runs=read_runs)
        if actual['chain_shape_ids']!=remaining_ids or actual['story_text']!=wanted:
            raise RuntimeError('TEXT_PRESERVATION_FAILED: remaining chain order or story differs')
        difference=rich_text_difference(wanted_runs,slice_runs(actual['text_runs'],0,length-count),
                                       verified_control_paints=verified_control_paints)
        if difference is not None:
            import json
            raise RuntimeError('TEXT_FORMAT_PRESERVATION_FAILED: remaining rich text differs: '+json.dumps(difference,ensure_ascii=False))
    after=read_text_flow_state(detached,read_story=read_story,read_runs=read_runs)
    verify_unlink_frame(before,after,op)
    new_id=_get_shape_id(detached)
    return {'op':'text.unlink_frame','shape_id':new_id,'replaced_source_id':old_id,
        'created_ids':[new_id],'deleted_ids':[old_id],
        'unlinked_shape_id':old_id,'isolated_shape_id':new_id,
        'before_chain_length':len(frames),'after_chain_length':1,
        'before_chain_shape_ids':before['chain_shape_ids'],'chain_shape_ids':[new_id],
        'remaining_chain_shape_ids':remaining_ids,'flow_participant_ids':[new_id,*remaining_ids],
        'detached_interval_utf16':{'start':start,'count':count},
        'cleared_empty_frame_duplicate':cleared_empty_copy,
        'trimmed_independent_frame_duplicate':trimmed_copy,
        'detached_native_control_paints_verified':sorted(detached_verified_paints),
        'restored_empty_paragraphs':restored_empty_paragraphs,
        'native_control_paints_verified':sorted(verified_control_paints),
        'detached_text':expected,'remaining_text':wanted,'story_text_preserved':True,
        'isolated_frame_preserved':True}
