"""Linked frame models and state."""
from __future__ import annotations
from typing import Any, Literal
from pydantic import Field
from core.contract_base import Target
from core.style_values import read_text_overflow
from core.flow_interval import _get_shape_id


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
    from core.style_values import resolved_native_style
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
            "overflow": None,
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
        "overflow": read_text_overflow(shape),
        "frame_text": frame_text,
        "frame_interval_utf16":frame_interval,
        "story_text": story_text,
        "text_runs": runs_data,
    }
