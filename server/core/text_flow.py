"""Native paragraph links and rich-text frame detachment for CorelDRAW v21.

LinkTo is used directly. Detachment uses a verified native duplicate/text-range
delete/frame-delete transaction because v21 UnLink/Redo corrupts stories and can
crash. Replacement IDs and exact UTF-16 text allocation remain explicit.
"""
from __future__ import annotations

from typing import Any, Literal
from pydantic import Field
from core.contract_base import Target


class LinkFrames(Target):
    """Typed operation to link an ending paragraph frame to an empty first paragraph frame."""
    op: Literal["text.link_frames"] = "text.link_frames"
    target_shape_id: str = Field(min_length=1,description="StaticID or name of the empty destination paragraph frame")


class UnlinkFrame(Target):
    """Typed operation to unlink a paragraph frame from a linked chain."""
    op: Literal["text.unlink_frame"] = "text.unlink_frame"


TEXT_FLOW_OPERATIONS = (LinkFrames, UnlinkFrame)
TEXT_FLOW_OP_NAMES = frozenset(cls.model_fields["op"].default for cls in TEXT_FLOW_OPERATIONS)


def _normalize_op(op: Any) -> dict[str, Any]:
    if hasattr(op, "model_dump"):
        return op.model_dump()
    if hasattr(op, "dict"):
        return op.dict()
    if isinstance(op, dict):
        return dict(op)
    return {}


def _get_shape_id(shape: Any) -> str:
    return str(getattr(shape, "StaticID", getattr(shape, "Name", "")))


def _get_chain_shape_ids(shape: Any) -> list[str]:
    """Read the native ordered collection; a failed getter is never partial success."""
    text=shape.Text
    frames=text.Frames
    if frames is None:raise RuntimeError('TEXT_FLOW_READBACK_FAILED: native frame collection unavailable')
    chain_ids=[_get_shape_id(frames.Item(i).FrameShape) for i in range(1,int(frames.Count)+1)]
    if not chain_ids or len(set(chain_ids))!=len(chain_ids) or _get_shape_id(shape) not in chain_ids:
        raise RuntimeError('TEXT_FLOW_READBACK_FAILED: incomplete or cyclic native frame collection')
    if hasattr(text,'FramesInLink') and int(text.FramesInLink)!=len(chain_ids):
        raise RuntimeError('TEXT_FLOW_READBACK_FAILED: native frame count differs')
    return chain_ids


def read_frame_properties(shape):
    """Keep the native frame layout separate from per-character attributes."""
    if not hasattr(shape,'_oleobj_'):return None
    from core.appearance import resolved_native_style
    from core.coordinates import PageGeometry
    frame=shape.Text.Frame;style=shape.Style
    page=shape.Page;factor=PageGeometry.read(page.Parent.Parent,page).factor
    fill=frame.Fill
    kind=int(fill.Type)
    if kind not in {0,1}:
        raise RuntimeError('FRAME_PAINT_READBACK_UNSUPPORTED: advanced frame background requires complete native resource readback')
    # v21 advertises Frame.Outline but its IDispatch getter returns
    # DISP_E_MEMBERNOTFOUND. The fully resolved frame style contains the real
    # frame outline and fill, including all inherited paint parameters.
    return {'style':resolved_native_style(style.GetProperty('frame')),
            'column_widths_mm':[round(float(frame.ColumnWidth(i))*factor,5) for i in range(1,int(frame.ColumnCount)+1)],
            'column_gutters_mm':[round(float(frame.ColumnGutter(i))*factor,5) for i in range(1,int(frame.ColumnCount))],
            'vertical_alignment':int(frame.VerticalAlignment),
            'fill_type':kind}


def preflight_link_frames(
    source_shape: Any,
    target_shape: Any,
    op: Any = None,
    doc: Any = None,
) -> dict[str, Any]:
    """Validate paragraph text frames before linking without mutating host state."""
    src_id = _get_shape_id(source_shape)
    tgt_id = _get_shape_id(target_shape)

    # 1. Reject locked shapes
    if bool(getattr(source_shape, "Locked", False)):
        raise ValueError(f"LOCKED_SHAPE: Source shape {src_id} is locked")
    if bool(getattr(target_shape, "Locked", False)):
        raise ValueError(f"LOCKED_SHAPE: Target shape {tgt_id} is locked")
    for item in (source_shape,target_shape):
        if not bool(getattr(getattr(item,'Layer',None),'Editable',True)):
            raise ValueError('LOCKED_SHAPE: Text frame layer is locked')

    # 2. Reject non-text shapes (cdrTextShape == 6)
    src_type = int(getattr(source_shape, "Type", 0))
    tgt_type = int(getattr(target_shape, "Type", 0))
    if src_type != 6 or getattr(source_shape, "Text", None) is None:
        raise ValueError(f"NON_PARAGRAPH_TEXT: Source shape {src_id} is not a text shape (Type={src_type})")
    if tgt_type != 6 or getattr(target_shape, "Text", None) is None:
        raise ValueError(f"NON_PARAGRAPH_TEXT: Target shape {tgt_id} is not a text shape (Type={tgt_type})")

    src_text = source_shape.Text
    tgt_text = target_shape.Text

    # 3. Reject artistic text (cdrParagraphText == 1, cdrArtisticText == 0)
    if int(getattr(src_text, "Type", 1)) not in {1,3}:
        raise ValueError(f"ARTISTIC_TEXT_REJECTED: Source shape {src_id} is artistic text, not paragraph text")
    if int(getattr(tgt_text, "Type", 1)) not in {1,3}:
        raise ValueError(f"ARTISTIC_TEXT_REJECTED: Target shape {tgt_id} is artistic text, not paragraph text")

    # 4. Reject self-cycles
    if src_id == tgt_id:
        raise ValueError(f"CYCLE_DETECTED: Source shape {src_id} cannot link to itself")

    # 5. Check if target is already part of source's chain
    source_chain_ids = _get_chain_shape_ids(source_shape)
    for i in range(1,int(src_text.Frames.Count)+1):
        peer=src_text.Frames.Item(i).FrameShape
        if bool(peer.Locked) or not bool(getattr(getattr(peer,'Layer',None),'Editable',True)):
            raise ValueError('LOCKED_SHAPE: a linked frame or its layer is locked')
    if tgt_id in source_chain_ids:
        raise ValueError(f"CYCLE_DETECTED: Target shape {tgt_id} is ALREADY_IN_CHAIN of source {src_id}")

    # 6. Source must be the ending frame of its chain
    src_frame = getattr(src_text, "Frame", None)
    if src_frame is None:
        raise ValueError(f"NON_PARAGRAPH_TEXT: Source shape {src_id} has no valid text frame")
    is_last = getattr(src_frame, "IsLast", None)
    has_next = getattr(src_frame, "Next", None) is not None
    if is_last is False or has_next:
        raise ValueError(f"NOT_ENDING_FRAME: Source shape {src_id} has Next frame and is not ending")

    # 7. Target must be the first frame of its chain
    tgt_frame = getattr(tgt_text, "Frame", None)
    if tgt_frame is None:
        raise ValueError(f"NON_PARAGRAPH_TEXT: Target shape {tgt_id} has no valid text frame")
    is_first = getattr(tgt_frame, "IsFirst", None)
    has_prev = getattr(tgt_frame, "Previous", None) is not None
    if is_first is False or has_prev:
        raise ValueError(f"NOT_FIRST_FRAME: Target shape {tgt_id} has Previous frame and is not first")

    # 8. Target frame must be empty
    is_empty = bool(getattr(tgt_frame, "Empty", False))
    tgt_range = getattr(tgt_frame, "Range", None)
    tgt_content = str(getattr(tgt_range, "Text", "")) if tgt_range is not None else ""
    if int(tgt_text.Frames.Count)>1:
        raise ValueError('FOREIGN_CHAIN_TARGET: destination is already linked to another story')
    if not is_empty or tgt_content or str(tgt_text.Story.Text):
        raise ValueError(f"NONEMPTY_DESTINATION: Target shape {tgt_id} already contains text ({len(tgt_content)} chars)")

    # 9. Target must not be part of a multi-frame foreign chain
    tgt_frames = getattr(tgt_text, "Frames", None)
    tgt_count = int(getattr(tgt_frames, "Count", 1)) if tgt_frames is not None else 1
    if tgt_count > 1:
        raise ValueError(f"FOREIGN_CHAIN_TARGET: Target shape {tgt_id} is already linked to a chain of length {tgt_count}")

    return {
        "valid": True,
        "source_shape_id": src_id,
        "target_shape_id": tgt_id,
        "source_is_last": True,
        "target_is_first": True,
        "target_is_empty": True,
        "source_chain_length": len(source_chain_ids),
        "source_overflow": bool(getattr(src_text, "Overflow", False)),
    }


def preflight_unlink_frame(
    shape: Any,
    op: Any = None,
    doc: Any = None,
) -> dict[str, Any]:
    """Validate paragraph text frame before unlinking without mutating host state."""
    shape_id = _get_shape_id(shape)

    # 1. Reject locked shape
    if bool(getattr(shape, "Locked", False)):
        raise ValueError(f"LOCKED_SHAPE: Shape {shape_id} is locked")

    # 2. Reject non-text shape
    shape_type = int(getattr(shape, "Type", 0))
    if shape_type != 6 or getattr(shape, "Text", None) is None:
        raise ValueError(f"NON_PARAGRAPH_TEXT: Shape {shape_id} is not a text shape (Type={shape_type})")

    text = shape.Text

    # 3. Reject artistic text
    if int(getattr(text, "Type", 1)) not in {1,3}:
        raise ValueError(f"ARTISTIC_TEXT_REJECTED: Shape {shape_id} is artistic text, not paragraph text")

    frame = getattr(text, "Frame", None)
    if frame is None:
        raise ValueError(f"NON_PARAGRAPH_TEXT: Shape {shape_id} has no valid text frame")

    # 4. Standalone frame guard (reject no-op)
    frames = getattr(text, "Frames", None)
    count = int(getattr(frames, "Count", 1)) if frames is not None else 1
    has_prev = getattr(frame, "Previous", None) is not None
    has_next = getattr(frame, "Next", None) is not None

    if count <= 1 and not has_prev and not has_next:
        raise ValueError(f"STANDALONE_NOOP: Shape {shape_id} is a standalone unlinked paragraph frame")
    for i in range(1,count+1):
        peer=text.Frames.Item(i).FrameShape
        if bool(peer.Locked) or not bool(getattr(getattr(peer,'Layer',None),'Editable',True)):
            raise ValueError('LOCKED_SHAPE: a linked frame or its layer is locked')

    frame_index = int(getattr(frame, "Index", 1))
    is_first = bool(getattr(frame, "IsFirst", not has_prev))
    is_last = bool(getattr(frame, "IsLast", not has_next))

    prev_id = _get_shape_id(frame.Previous.FrameShape) if has_prev and hasattr(frame.Previous, "FrameShape") else None
    next_id = _get_shape_id(frame.Next.FrameShape) if has_next and hasattr(frame.Next, "FrameShape") else None

    return {
        "valid": True,
        "shape_id": shape_id,
        "chain_length": count,
        "frame_index": frame_index,
        "is_first": is_first,
        "is_last": is_last,
        "previous_shape_id": prev_id,
        "next_shape_id": next_id,
    }


def read_text_flow_state(
    shape: Any,
    read_story: Any = None,
    read_runs: Any = None,
) -> dict[str, Any]:
    """Read complete paragraph text frame flow state and chain connectivity."""
    shape_id = _get_shape_id(shape)
    text = getattr(shape, "Text", None)
    if text is None:
        return {
            "shape_id": shape_id,
            "text_type": "unknown",
            "chain_length": 0,
            "chain_shape_ids": [shape_id],
        }

    is_artistic = bool(getattr(text, "IsArtisticText", int(getattr(text, "Type", 1)) == 0))
    text_type = "artistic" if is_artistic else "paragraph"

    frame = getattr(text, "Frame", None)
    has_prev = bool(getattr(frame, "Previous", None) is not None) if frame is not None else False
    has_next = bool(getattr(frame, "Next", None) is not None) if frame is not None else False

    is_first = bool(getattr(frame, "IsFirst", not has_prev)) if frame is not None else True
    is_last = bool(getattr(frame, "IsLast", not has_next)) if frame is not None else True
    is_empty = bool(getattr(frame, "Empty", False)) if frame is not None else False
    frame_index = int(getattr(frame, "Index", 1)) if frame is not None else 1

    prev_id = None
    if has_prev and hasattr(frame.Previous, "FrameShape"):
        prev_id = _get_shape_id(frame.Previous.FrameShape)

    next_id = None
    if has_next and hasattr(frame.Next, "FrameShape"):
        next_id = _get_shape_id(frame.Next.FrameShape)

    chain_ids = _get_chain_shape_ids(shape)
    chain_length = len(chain_ids)

    # Read frame-specific text
    frame_text = ""
    frame_interval = None
    if frame is not None and getattr(frame, "Range", None) is not None:
        visible=frame.Range
        frame_text = str(getattr(visible, "Text", ""))
        if hasattr(visible,'Start') and hasattr(visible,'Length'):
            frame_interval={'start':int(visible.Start),'count':int(visible.Length)}

    # Read story-wide text
    if callable(read_story):
        story_text = str(read_story(shape))
    else:
        story = getattr(text, "Story", None)
        story_text = str(getattr(story, "Text", frame_text)) if story is not None else frame_text

    # Read runs callback if provided
    runs_data = None
    if callable(read_runs):
        runs_data = read_runs(shape)

    return {
        "shape_id": shape_id,
        "text_type": text_type,
        "frame_index": frame_index,
        "chain_length": chain_length,
        "is_first": is_first,
        "is_last": is_last,
        "is_empty": is_empty,
        "has_next": has_next,
        "has_previous": has_prev,
        "next_shape_id": next_id,
        "previous_shape_id": prev_id,
        "chain_shape_ids": chain_ids,
        "overflow": bool(getattr(text, "Overflow", False)),
        "frame_text": frame_text,
        "frame_interval_utf16":frame_interval,
        "story_text": story_text,
        "text_runs": runs_data,
    }


def verify_link_frames(
    before: dict[str, Any],
    after: dict[str, Any],
    op: Any = None,
) -> dict[str, Any]:
    """Verify before/after readback states after text.link_frames operation."""
    if before == after:
        raise RuntimeError("NO_OP_FAILED: text.link_frames produced no state change in frame chain")

    if after["chain_length"] != before["chain_length"] + 1:
        raise RuntimeError(
            f"TOPOLOGY_FAILED: Chain length did not increase as expected: "
            f"before={before['chain_length']}, after={after['chain_length']}"
        )

    op_dict = _normalize_op(op)
    target_id = op_dict.get("target_shape_id")

    if target_id is not None:
        target_id_str = str(target_id)
        if after.get("next_shape_id") != target_id_str:
            raise RuntimeError(
                f"TOPOLOGY_FAILED: Source frame next_shape_id is {after.get('next_shape_id')}, expected {target_id_str}"
            )
        if target_id_str not in after.get("chain_shape_ids", []):
            raise RuntimeError(
                f"TOPOLOGY_FAILED: Target shape {target_id_str} not found in after chain_shape_ids {after.get('chain_shape_ids')}"
            )

    # Check chain order: source must precede target
    chain = after.get("chain_shape_ids", [])
    src_id = before["shape_id"]
    if target_id is not None and chain!=[*before['chain_shape_ids'],str(target_id)]:
        raise RuntimeError('TOPOLOGY_FAILED: existing linked frame order changed')
    if src_id in chain and target_id is not None:
        src_idx = chain.index(src_id)
        tgt_idx = chain.index(str(target_id))
        if tgt_idx != src_idx + 1:
            raise RuntimeError(
                f"TOPOLOGY_FAILED: Target {target_id} is at index {tgt_idx}, expected {src_idx + 1} immediately after source {src_id}"
            )

    # Full story text preservation check
    before_story = before.get("story_text", "")
    after_story = after.get("story_text", "")
    if before_story != after_story:
        raise RuntimeError(
            f"TEXT_PRESERVATION_FAILED: Story text content was lost during frame link: "
            f"before_len={len(before_story)}, after_len={len(after_story)}"
        )
    if before.get('text_runs') is not None and before['text_runs']!=after.get('text_runs'):
        raise RuntimeError('TEXT_FORMAT_PRESERVATION_FAILED: linking changed the rich story')

    return {
        "verified": True,
        "op": "text.link_frames",
        "source_shape_id": before["shape_id"],
        "target_shape_id": after.get("next_shape_id"),
        "chain_length": after["chain_length"],
        "chain_shape_ids": after["chain_shape_ids"],
        "story_text_preserved": True,
        "flow_participant_ids": after['chain_shape_ids'],
    }


def verify_unlink_frame(
    before: dict[str, Any],
    after: dict[str, Any],
    op: Any = None,
) -> dict[str, Any]:
    """Verify before/after readback states after text.unlink_frame operation."""
    if before == after:
        raise RuntimeError("NO_OP_FAILED: text.unlink_frame produced no state change in frame chain")

    # Unlinked frame must now be standalone (chain_length == 1, is_first == True, is_last == True)
    if after["chain_length"] != 1 or not after["is_first"] or not after["is_last"]:
        raise RuntimeError(
            f"TOPOLOGY_FAILED: Unlinked frame {after['shape_id']} is still linked: "
            f"chain_length={after['chain_length']}, is_first={after['is_first']}, is_last={after['is_last']}"
        )

    return {
        "verified": True,
        "op": "text.unlink_frame",
        "unlinked_shape_id": before["shape_id"],
        "isolated_shape_id": after["shape_id"],
        "before_chain_length": before["chain_length"],
        "after_chain_length": after["chain_length"],
        "isolated_frame_preserved": True,
    }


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


def _utf16_slice(text,start,end):
    return text.encode('utf-16-le')[start*2:end*2].decode('utf-16-le')


def slice_runs(runs,start,end):
    """Keep every native attribute while taking an exact UTF-16 interval."""
    result=[]
    for row in runs:
        lo=max(start,row['Start']);hi=min(end,row['Start']+row['Length'])
        if hi<=lo:continue
        item={**row,'Start':lo-start,'Length':hi-lo,
              'Text':_utf16_slice(row['Text'],lo-row['Start'],hi-row['Start'])}
        # Native EnumRanges may split identical formats at script boundaries.
        attributes=lambda value:{k:v for k,v in value.items() if k not in {'Start','Length','Text'}}
        if result and result[-1]['Start']+result[-1]['Length']==item['Start'] and attributes(result[-1])==attributes(item):
            result[-1]={**result[-1],'Length':result[-1]['Length']+item['Length'],'Text':result[-1]['Text']+item['Text']}
        else:result.append(item)
    return result


def rich_text_difference(expected,actual,*,verified_control_paints=()):
    """Compare every complete interval independently of native range grouping.

    Corel recomputes unused script encoding metadata on a carriage-return-only
    interval after deleting into an empty first paragraph. There is no glyph
    in that interval. Keep font identities, all metrics, paints, features and
    explicit paragraph properties; normalize only those encoding charsets.
    """
    from copy import deepcopy
    if ''.join(r['Text'] for r in expected)!=''.join(r['Text'] for r in actual):return {'path':'/Text','reason':'story text differs'}
    extent=lambda rows:max((r['Start']+r['Length'] for r in rows),default=0)
    if extent(expected)!=extent(actual):return {'path':'/Length','reason':'story extent differs'}
    cuts=sorted({v for rows in (expected,actual) for r in rows for v in (r['Start'],r['Start']+r['Length'])})
    for start,end in zip(cuts,cuts[1:]):
        left,right=slice_runs(expected,start,end),slice_runs(actual,start,end)
        if len(left)!=1 or len(right)!=1:return {'start':start,'end':end,'reason':'incomplete range coverage'}
        def canonical(row):
            row=deepcopy(row)
            if row['Text'] and not row['Text'].strip('\r\n'):
                character=row.get('native_styles',{}).get('character',{})
                for script in ('latin','farEast','RTL'):character.get(script,{}).pop('charset',None)
                fill=character.get('fill',{})
                if str(fill.get('type'))=='1':
                    # A CR sliced out of a normal paragraph still carries its
                    # parent ObjectStyle's dormant secondaryColor. A separately
                    # materialized control paint cannot observe that field:
                    # v21 Fill.CopyAssign leaves arbitrary destination sentinels
                    # unchanged. Compare the same source-backed uniform paint
                    # representation on both sides; primary ink stays strict.
                    fill.pop('secondaryColor',None)
                if all(i in verified_control_paints for i in range(start,end)):
                    # These two opaque native objects have already been
                    # checked by Fill/Outline.CompareWith against the saved
                    # originals. Their empty-range ObjectStyle cache is not
                    # authoritative. Final transaction readback checks the
                    # complete materialized paints outside the command group.
                    character.pop('fill',None);character.pop('outline',None)
            return row
        before,after=canonical(left[0]),canonical(right[0])
        if before!=after:
            from core.verification import differences
            return {'start':start,'end':end,'changes':differences(before,after)[:3]}
    return None


def same_rich_text(expected,actual):
    return rich_text_difference(expected,actual) is None


def detached_interval_utf16(shape,frames,original):
    """Include unallocated overflow when the last frame has no visible Range."""
    length=len(original.encode('utf-16-le'))//2
    visible=shape.Text.Frame.Range
    start=int(visible.Start) if visible is not None else length
    count=int(visible.Length) if visible is not None else 0
    if bool(shape.Text.Frame.IsLast):
        if visible is None and bool(shape.Text.Overflow):
            ends=[]
            for peer in frames:
                if _get_shape_id(peer)==_get_shape_id(shape):break
                allocated=peer.Text.Frame.Range
                if allocated is not None:ends.append(int(allocated.Start)+int(allocated.Length))
            start=max(ends,default=0)
        count=length-start
    if not 0<=start<=start+count<=length:
        raise RuntimeError('TEXT_ALLOCATION_FAILED: native frame interval exceeds its story')
    return start,count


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


def apply_unlink_frame(shape,op=None,doc=None,geo=None,read_story=None,read_runs=None):
    """Detach an editable frame with exact text allocation and a native replacement.

    v21 UnLink/Redo can corrupt stories and crash. Duplicate preserves the native
    frame; rich attributes are copied before removing its text and original
    frame. The final frame carries overflow too. Other frames reflow the rest.
    The replacement identity is explicit in the receipt and verified by caller.
    """
    from core.appearance import read_text_runs,TEXT_RUN_FIELDS,PARAGRAPH_FIELDS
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
    original_runs=read_runs(shape)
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
