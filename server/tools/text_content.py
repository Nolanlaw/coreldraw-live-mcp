"""Styling, frame fit and overflow."""
from core.connection import get_connection
from core.models import ToolResult
from core.text_edits import (
    _get_text_content, _set_text_content, _set_text_font, _set_text_size, _set_text_bold,
)
from tools.text_lookup import _find_text_shape, _CDR_PARAGRAPH_TEXT, _ALIGNMENT_MAP


def _apply_default_text_style(shape, frame_height: float) -> None:
    text = shape.Text
    size = max(8.0, min(18.0, frame_height * 0.55))
    _set_text_size(text, size)
    try:
        shape.Fill.UniformColor.CMYKAssign(0, 0, 0, 100)
    except Exception:
        pass


def set_text_content(shape_id: str, content: str) -> ToolResult:
    """Replace text content; shape_id accepts a shape name or StaticID."""
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW is not connected")

    def _set():
        shape = _find_text_shape(shape_id)
        if shape is None:
            raise ValueError(f"Text shape not found: {shape_id}")
        old_content = _get_text_content(shape.Text)
        _set_text_content(shape.Text, content)
        text_type = "paragraph" if shape.Text.Type == _CDR_PARAGRAPH_TEXT else "artistic"
        return {"shape_id": shape_id, "old_content": old_content, "new_content": content, "text_type": text_type}

    result = conn.safe_call(_set)
    if result["success"]:
        return ToolResult.ok(f"Text replaced: '{result['result']['old_content']}' → '{content}'", **result["result"])
    return ToolResult.fail(result.get("error", "Text replacement failed"))


def set_text_style(
    shape_id: str,
    font: str = "",
    size: float = 0,
    bold: bool = False,
    italic: bool = False,
    alignment: str = "",
    font_name: str = "",
    font_size: float = 0,
) -> ToolResult:
    """Set font, size, bold, italic, and alignment for a text shape."""
    font = font or font_name
    size = size if size > 0 else font_size
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW is not connected")

    def _style():
        shape = _find_text_shape(shape_id)
        if shape is None:
            raise ValueError(f"Text shape not found: {shape_id}")
        changes = {}
        text = shape.Text
        if font:
            _set_text_font(text, font)
            changes["font"] = font
        if size > 0:
            _set_text_size(text, size)
            changes["size"] = size
        if bold:
            _set_text_bold(text, True)
            changes["bold"] = True
        if italic:
            try:
                text.FontProperties.Italic = True
                changes["italic"] = True
            except Exception:
                pass
        if alignment and alignment in _ALIGNMENT_MAP:
            try:
                text.Alignment = _ALIGNMENT_MAP[alignment]
                changes["alignment"] = alignment
            except Exception:
                pass
        if not changes:
            raise ValueError("No style changes were specified")
        return {"shape_id": shape_id, "changes": changes}

    result = conn.safe_call(_style)
    if result["success"]:
        changes = result["result"]["changes"]
        return ToolResult.ok(f"Text style updated: {changes}", **result["result"])
    return ToolResult.fail(result.get("error", "Text styling failed"))


def fit_text_to_frame(shape_id: str) -> ToolResult:
    """Fit paragraph text to its frame."""
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW is not connected")

    def _fit():
        shape = _find_text_shape(shape_id)
        if shape is None:
            raise ValueError(f"Text shape not found: {shape_id}")
        if shape.Text.Type != _CDR_PARAGRAPH_TEXT:
            raise ValueError(f"Fit-to-frame requires paragraph text; current type: {shape.Text.Type}")
        shape.Text.FitTextToFrame = True
        return {"shape_id": shape_id, "fitted": True}

    result = conn.safe_call(_fit)
    if result["success"]:
        return ToolResult.ok("Text fitted to frame", **result["result"])
    return ToolResult.fail(result.get("error", "Text fit-to-frame failed"))


def check_text_overflow(shape_id: str) -> ToolResult:
    """Check whether paragraph text overflows its frame."""
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW is not connected")

    def _check():
        shape = _find_text_shape(shape_id)
        if shape is None:
            raise ValueError(f"Text shape not found: {shape_id}")
        text_type = shape.Text.Type
        overflowing = False
        if text_type == _CDR_PARAGRAPH_TEXT:
            try:
                overflowing = shape.Text.Overflows
            except Exception:
                try:
                    overflowing = shape.Text.IsOverflowing
                except Exception:
                    pass
        content_length = 0
        content_length = len(_get_text_content(shape.Text))
        return {
            "shape_id": shape_id,
            "overflowing": overflowing,
            "text_type": "paragraph" if text_type == _CDR_PARAGRAPH_TEXT else "artistic",
            "content_length": content_length,
        }

    result = conn.safe_call(_check)
    if result["success"]:
        status = "overflowing" if result["result"]["overflowing"] else "normal"
        return ToolResult.ok(f"Text status: {status}", **result["result"])
    return ToolResult.fail(result.get("error", "Text overflow check failed"))
