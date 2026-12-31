# Modified for the CorelDRAW 2019 local fork; see CHANGELOG.md.
"""Shared unit scopes, drawing checks and object identity."""

from functools import wraps
from pathlib import Path
from core.appearance import read_text_overflow
from core.connection import get_connection
from core.constants import cdr
from core.models import ToolResult
from tools import colors


_TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "templates"


def _layout_tool(func):
    """Propagate failed drawing and export operations through the public ToolResult API."""
    @wraps(func)
    def run(*args, **kwargs):
        try:
            return func(*args, **kwargs)
        except Exception as exc:
            return ToolResult.fail(str(exc), code="LAYOUT_FAILED")
    return run


def _require(result):
    if not result.success:
        raise RuntimeError(result.error or result.message or "Layout operation failed")
    return result.data or {}


def _created_id(result):
    sid = _require(result).get("shape_id")
    if not sid:
        raise RuntimeError("Drawing operation did not return a shape ID")
    return sid


def _fill_cmyk(shape_id, c, m, y, k):
    _require(colors.set_fill_cmyk(c=c, m=m, y=y, k=k, shape_id=shape_id))


def _millimeter_drawing(func):
    """Run drawing commands on the existing document with its unit restored on every exit."""
    @wraps(func)
    def draw(*args, **kwargs):
        conn = get_connection()
        if not conn.status.connected:
            return ToolResult.fail("CorelDRAW 未连接")

        def action():
            doc = conn.app.ActiveDocument
            if not doc:
                raise RuntimeError("没有打开的文档")
            original_unit = doc.Unit
            try:
                doc.Unit = cdr("cdrMillimeter")
                return func(*args, **kwargs)
            finally:
                doc.Unit = original_unit

        result = conn.safe_call(action, idempotent=False)
        if not result["success"]:
            return ToolResult.fail(result.get("error") or "Drawing operation failed")
        return result["result"]
    return draw


def _text_shapes(collection):
    for shape in collection:
        if shape.Type == cdr("cdrTextShape"):
            yield shape
        for owner in (shape, getattr(shape, "PowerClip", None)):
            children = getattr(owner, "Shapes", None)
            if children is not None:
                yield from _text_shapes(children)


def _check_frame_overflow(doc):
    for page in doc.Pages:
        for shape in _text_shapes(page.Shapes):
            overflow = read_text_overflow(shape)
            if overflow is not False:
                reason = "text overflow" if overflow else "unknown text overflow"
                raise RuntimeError(f"{reason} in {getattr(shape, 'Name', '')}")
