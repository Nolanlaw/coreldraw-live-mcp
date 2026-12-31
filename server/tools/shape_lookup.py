# Modified for the CorelDRAW 2019 local fork; see CHANGELOG.md.
"""Selection and bounds utilities."""

from core.connection import get_connection
from core.models import ToolResult


def _static_id(shape) -> str:
    """Return CorelDRAW StaticID in the string form expected by tools."""
    return str(shape.StaticID)


def _shape_matches(shape, shape_id: str) -> bool:
    target = str(shape_id)
    try:
        if str(shape.StaticID) == target:
            return True
    except Exception:
        pass
    try:
        return shape.Name == target
    except Exception:
        return False


def _create_shape_range(shapes):
    conn = get_connection()
    shape_range = conn.app.CreateShapeRange()
    for shape in shapes:
        shape_range.Add(shape)
    return shape_range


def _find_shape(shape_id: str):
    """按名称或 StaticID 查找形状。返回 Shape 对象或 None。"""
    conn = get_connection()
    doc = conn.app.ActiveDocument
    if not doc:
        return None
    try:
        page = doc.ActivePage
        shapes = page.Shapes
        # 先尝试按名称查找
        try:
            return shapes(shape_id)
        except Exception:
            pass
        # 遍历匹配
        for s in shapes:
            if _shape_matches(s, shape_id):
                return s
        return None
    except Exception:
        return None


def _shape_info(shape) -> dict:
    """提取形状信息"""
    try:
        info = {
            "name": shape.Name if shape.Name else "",
            "type": shape.Type,
            "width": round(shape.SizeWidth, 2),
            "height": round(shape.SizeHeight, 2),
        }
        try:
            info["center_x"] = round(shape.CenterX, 2)
            info["center_y"] = round(shape.CenterY, 2)
        except Exception:
            pass
        return info
    except Exception:
        return {"name": "", "type": -1}


def find_shape_by_name(name: str) -> ToolResult:
    """按名称查找形状。返回形状的 ID、类型、尺寸等。"""
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW 未连接")

    def _find():
        shape = _find_shape(name)
        if shape is None:
            return {"found": False, "name": name}
        return {"found": True, **_shape_info(shape), "shape_id": _static_id(shape)}

    result = conn.safe_call(_find)
    if result["success"]:
        if result["result"]["found"]:
            return ToolResult.ok(f"找到形状: {name}", **result["result"])
        return ToolResult.ok(f"未找到形状: {name}", **result["result"])
    return ToolResult.fail(result.get("error", "查找形状失败"))


# ========== P0 排版必需品 ==========

_ALIGN_DIRECTIONS = {"left", "center", "right", "top", "middle", "bottom"}
_Z_ORDER_ACTIONS = {"front", "back", "forward", "backward"}
_CDR_MILLIMETER = 3


def _get_shape_bounds(shape):
    """获取形状的边界信息（位置 + 尺寸），用于对齐/分布计算。返回 dict 或 None。"""
    try:
        x = shape.PositionX
        y = shape.PositionY
        w = shape.SizeWidth
        h = shape.SizeHeight
        return {
            "x": x, "y": y, "w": w, "h": h,
            "center_x": x + w / 2, "center_y": y + h / 2,
            "right": x + w, "bottom": y + h,
        }
    except Exception:
        return None


def _get_page_size(doc):
    """获取当前页面的宽度和高度（mm）。"""
    try:
        doc.Unit = _CDR_MILLIMETER
        page = doc.ActivePage
        return page.SizeWidth, page.SizeHeight
    except Exception:
        return 0, 0
