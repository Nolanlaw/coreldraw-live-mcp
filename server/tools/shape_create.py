# Modified for the CorelDRAW 2019 local fork; see CHANGELOG.md.
"""Native primitives and imports."""

from core.connection import get_connection
from core.models import ToolResult
from core.coordinates import top_left_to_corel_bounds
from tools.shape_lookup import _static_id, _shape_info


def create_rectangle(x: float, y: float, width: float, height: float, corner_radius: float = 0, top_left: bool = True) -> ToolResult:
    """创建矩形。x,y 默认位 Top-Left 坐标 (top_y=距离顶部的距离)，支持圆角 (corner_radius)。"""
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW 未连接")

    def _create():
        doc = conn.app.ActiveDocument
        page_h = doc.ActivePage.SizeHeight if doc else 297.0
        layer = doc.ActivePage.ActiveLayer
        r = corner_radius if corner_radius > 0 else 0
        if top_left:
            left, bottom, right, top = top_left_to_corel_bounds(x, y, width, height, page_h)
        else:
            left, bottom, right, top = x, y, x + width, y + height
        shape = layer.CreateRectangle(left, bottom, right, top, r, r, r, r)
        shape.Name = f"rect_{shape.StaticID}"
        return {"shape_id": _static_id(shape), **_shape_info(shape), "corner_radius": corner_radius}

    result = conn.safe_call(_create)
    if result["success"]:
        return ToolResult.ok(f"矩形创建成功: {width}×{height}", **result["result"])
    return ToolResult.fail(result.get("error", "创建矩形失败"))


def create_ellipse(cx: float, cy: float, rx: float, ry: float, top_left: bool = True) -> ToolResult:
    """创建椭圆。cx,cy 为中心坐标 (top_left=True 时 cy 为距离顶部的距离)，rx,ry 为 X/Y 半径。"""
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW 未连接")

    def _create():
        doc = conn.app.ActiveDocument
        page_h = doc.ActivePage.SizeHeight if doc else 297.0
        layer = doc.ActivePage.ActiveLayer
        corel_cy = (page_h - cy) if top_left else cy
        left = cx - rx
        top = corel_cy + ry
        right = cx + rx
        bottom = corel_cy - ry
        shape = layer.CreateEllipse(left, top, right, bottom)
        shape.Name = f"ellipse_{shape.StaticID}"
        return {"shape_id": _static_id(shape), **_shape_info(shape), "rx": rx, "ry": ry}

    result = conn.safe_call(_create)
    if result["success"]:
        return ToolResult.ok(f"椭圆创建成功: rx={rx}, ry={ry}", **result["result"])
    return ToolResult.fail(result.get("error", "创建椭圆失败"))


def create_line(x1: float, y1: float, x2: float, y2: float, top_left: bool = True) -> ToolResult:
    """创建直线段。y1, y2 默认位 Top-Left 坐标 (距离顶部的距离)。"""
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW 未连接")

    def _create():
        doc = conn.app.ActiveDocument
        page_h = doc.ActivePage.SizeHeight if doc else 297.0
        layer = doc.ActivePage.ActiveLayer
        cy1 = (page_h - y1) if top_left else y1
        cy2 = (page_h - y2) if top_left else y2
        shape = layer.CreateLineSegment(x1, cy1, x2, cy2)
        shape.Name = f"line_{shape.StaticID}"
        return {"shape_id": _static_id(shape), **_shape_info(shape), "x1": x1, "y1": y1, "x2": x2, "y2": y2}

    result = conn.safe_call(_create)
    if result["success"]:
        return ToolResult.ok("直线创建成功", **result["result"])
    return ToolResult.fail(result.get("error", "创建直线失败"))



def import_svg(path: str, x: float = 0, y: float = 0) -> ToolResult:
    """导入 SVG 文件到当前文档。返回导入的形状信息。"""
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW 未连接")

    def _import():
        import os
        if not os.path.isfile(path):
            raise FileNotFoundError(f"SVG 文件不存在: {path}")
        doc = conn.app.ActiveDocument
        doc.Import(path)
        if x != 0 or y != 0:
            try:
                shapes = doc.ActivePage.Shapes
                if shapes.Count > 0:
                    last_shape = shapes.Last
                    last_shape.SetPosition(x, y)
                    return {"path": path, "shape_id": _static_id(last_shape), **_shape_info(last_shape), "x": x, "y": y}
            except Exception:
                pass
        return {"path": path, "status": "imported"}

    result = conn.safe_call(_import)
    if result["success"]:
        return ToolResult.ok(f"SVG 已导入: {path}", **result["result"])
    return ToolResult.fail(result.get("error", "导入 SVG 失败"))


def import_image(path: str, x: float = 0, y: float = 0, width: float = 0, height: float = 0) -> ToolResult:
    """导入位图到当前文档。可指定位置和尺寸。"""
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW 未连接")

    def _import():
        import os
        if not os.path.isfile(path):
            raise FileNotFoundError(f"图片文件不存在: {path}")
        doc = conn.app.ActiveDocument
        doc.Import(path)
        try:
            shapes = doc.ActivePage.Shapes
            if shapes.Count > 0:
                last_shape = shapes.Last
                if x != 0 or y != 0:
                    last_shape.SetPosition(x, y)
                if width > 0 and height > 0:
                    last_shape.SetSize(width, height)
                return {"path": path, "shape_id": _static_id(last_shape), **_shape_info(last_shape), "x": x, "y": y}
        except Exception:
            pass
        return {"path": path, "status": "imported"}

    result = conn.safe_call(_import)
    if result["success"]:
        return ToolResult.ok(f"图片已导入: {path}", **result["result"])
    return ToolResult.fail(result.get("error", "导入图片失败"))
