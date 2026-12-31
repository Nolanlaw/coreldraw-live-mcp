"""Map a linked frame to the UTF-16 interval it owns on detachment."""
from __future__ import annotations

from typing import Any

from core.style_values import read_text_overflow


def _get_shape_id(shape: Any) -> str:
    return str(getattr(shape, "StaticID", getattr(shape, "Name", "")))


def detached_interval_utf16(shape, frames, original):
    """Include unallocated overflow when the last frame has no visible Range."""
    length = len(original.encode("utf-16-le")) // 2
    visible = shape.Text.Frame.Range
    start = int(visible.Start) if visible is not None else length
    count = int(visible.Length) if visible is not None else 0
    if bool(shape.Text.Frame.IsLast):
        overflow = read_text_overflow(shape) if visible is None else False
        if overflow is None:
            raise RuntimeError("TEXT_ALLOCATION_FAILED: final frame overflow is unknown")
        if overflow:
            ends = []
            for peer in frames:
                if _get_shape_id(peer) == _get_shape_id(shape):
                    break
                allocated = peer.Text.Frame.Range
                if allocated is not None:
                    ends.append(int(allocated.Start) + int(allocated.Length))
            start = max(ends, default=0)
        count = length - start
    if not 0 <= start <= start + count <= length:
        raise RuntimeError("TEXT_ALLOCATION_FAILED: native frame interval exceeds its story")
    return start, count
