"""Link and unlink guards."""
from __future__ import annotations
from typing import Any
from core.style_values import read_text_overflow
from core.flow_interval import _get_shape_id
from core.flow_frames import _get_chain_shape_ids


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
        "source_overflow": read_text_overflow(source_shape),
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
