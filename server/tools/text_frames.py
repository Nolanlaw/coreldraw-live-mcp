"""Frame/artistic creation, conversion and alignment."""
from core.connection import get_connection
from core.models import ToolResult
from core.text_edits import _set_text_font, _set_text_size, _set_text_bold
from tools.text_lookup import _find_text_shape, _CDR_PARAGRAPH_TEXT, _CDR_MILLIMETER
from tools.text_content import _apply_default_text_style


def convert_text_to_curves(shape_id: str) -> ToolResult:
    """Convert text to curves to remove production font dependencies."""
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW is not connected")

    def _convert():
        shape = _find_text_shape(shape_id)
        if shape is None:
            raise ValueError(f"Text shape not found: {shape_id}")
        shape.ConvertToCurves()
        return {"shape_id": shape_id, "converted": True}

    result = conn.safe_call(_convert)
    if result["success"]:
        return ToolResult.ok(f"Text converted to curves: {shape_id}", **result["result"])
    return ToolResult.fail(result.get("error", "Text-to-curves conversion failed"))


def create_text_frame(x: float, y: float, width: float, height: float, text: str, top_left: bool = True) -> ToolResult:
    """Create a paragraph text frame using top-left coordinates by default."""
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW is not connected")

    def _create():
        doc = conn.app.ActiveDocument
        doc.Unit = _CDR_MILLIMETER
        page_h = doc.ActivePage.SizeHeight if doc else 297.0
        layer = doc.ActivePage.ActiveLayer
        if top_left:
            left = x
            right = x + width
            top = page_h - y
            bottom = page_h - y - height
        else:
            left, top = x, y
            right, bottom = x + width, y + height
        shape = layer.CreateParagraphText(left, top, right, bottom, text)
        _apply_default_text_style(shape, height)
        shape.Name = f"text_{shape.StaticID}"
        return {
            "shape_id": str(shape.StaticID),
            "name": shape.Name,
            "width": width,
            "height": height,
            "x": x,
            "y": y,
            "content": text,
        }

    result = conn.safe_call(_create)
    if result["success"]:
        return ToolResult.ok(f"Text frame created: {width}×{height}", **result["result"])
    return ToolResult.fail(result.get("error", "Text-frame creation failed"))


def create_artistic_text(x: float, y: float, text: str, font_size: float = 12.0, bold: bool = False, top_left: bool = True) -> ToolResult:
    """Create one-line artistic text using top-left coordinates by default."""
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW is not connected")

    def _create():
        doc = conn.app.ActiveDocument
        doc.Unit = _CDR_MILLIMETER
        page_h = doc.ActivePage.SizeHeight if doc else 297.0
        layer = doc.ActivePage.ActiveLayer
        cy = (page_h - y) if top_left else y
        shape = layer.CreateArtisticText(x, cy, text)
        _set_text_size(shape.Text, font_size)
        if bold:
            _set_text_bold(shape.Text, True)
        shape.Name = f"art_text_{shape.StaticID}"
        return {
            "shape_id": str(shape.StaticID),
            "name": shape.Name,
            "x": x,
            "y": y,
            "content": text,
            "font_size": font_size,
        }

    result = conn.safe_call(_create)
    if result["success"]:
        return ToolResult.ok(f"Artistic text created: {text}", **result["result"])
    return ToolResult.fail(result.get("error", "Artistic-text creation failed"))


def set_text_alignment(shape_id: str, align_h: str = "left", align_v: str = "top") -> ToolResult:
    """Set horizontal and vertical text alignment."""
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW is not connected")

    h_map = {"left": 0, "right": 1, "center": 3, "justify": 4}
    v_map = {"top": 0, "center": 1, "middle": 1, "bottom": 2, "justify": 3}

    def _align():
        shape = _find_text_shape(shape_id)
        if shape is None:
            raise ValueError(f"Text shape not found: {shape_id}")
        
        t = shape.Text
        if align_h and align_h.lower() in h_map:
            try:
                t.Alignment = h_map[align_h.lower()]
            except Exception:
                try:
                    t.Story.Alignment = h_map[align_h.lower()]
                except Exception:
                    pass

        if align_v and align_v.lower() in v_map and shape.Text.Type == _CDR_PARAGRAPH_TEXT:
            try:
                frame = t.Frame
                frame.VerticalAlignment = v_map[align_v.lower()]
            except Exception:
                pass

        return {"shape_id": shape_id, "align_h": align_h, "align_v": align_v}

    result = conn.safe_call(_align)
    if result["success"]:
        return ToolResult.ok(f"Text alignment updated: horizontal={align_h}, vertical={align_v}", **result["result"])
    return ToolResult.fail(result.get("error", "Text alignment failed"))


def set_text_font_and_size(
    shape_id: str,
    font_name: str = "",
    font_size: float = 0.0,
    bold: bool = False,
    italic: bool = False,
    r: int = -1,
    g: int = -1,
    b: int = -1,
) -> ToolResult:
    """Set a text shape's font, size, bold, italic, and RGB color."""
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW is not connected")

    def _format():
        shape = _find_text_shape(shape_id)
        if shape is None:
            raise ValueError(f"Text shape not found: {shape_id}")
        
        t = shape.Text
        if font_name:
            _set_text_font(t, font_name)
        if font_size > 0:
            _set_text_size(t, font_size)
        if bold:
            _set_text_bold(t, True)
        if italic:
            try:
                t.FontProperties.Italic = True
            except Exception:
                pass

        if r >= 0 and g >= 0 and b >= 0:
            try:
                shape.Fill.UniformColor.RGBAssign(r, g, b)
            except Exception:
                pass

        return {
            "shape_id": shape_id,
            "font_name": font_name,
            "font_size": font_size,
            "bold": bold,
            "italic": italic,
            "color_rgb": [r, g, b] if r >= 0 else None,
        }

    result = conn.safe_call(_format)
    if result["success"]:
        return ToolResult.ok("Text formatting updated", **result["result"])
    return ToolResult.fail(result.get("error", "Text formatting failed"))
