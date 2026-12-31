# Modified for the CorelDRAW 2019 local fork; see CHANGELOG.md.
"""Alignment and distribution."""

from core.connection import get_connection
from core.models import ToolResult
from tools.shape_lookup import _find_shape, _ALIGN_DIRECTIONS, _get_shape_bounds, _get_page_size


def align_shapes(shape_ids: str, alignment: str, reference: str = "selection") -> ToolResult:
    """将多个形状对齐。alignment: left/center/right/top/middle/bottom。
    reference='selection' 在形状间对齐，reference='page' 对齐到页面边缘。
    shape_ids 为逗号分隔的形状 ID 或名称列表。"""
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW 未连接")

    alignment = alignment.lower()
    if alignment not in _ALIGN_DIRECTIONS:
        return ToolResult.fail(f"不支持的对齐方式: {alignment}，可选: {', '.join(sorted(_ALIGN_DIRECTIONS))}")

    def _align():
        ids = [s.strip() for s in shape_ids.split(",") if s.strip()]
        if not ids:
            raise ValueError("请提供至少一个形状 ID")

        shapes = []
        bounds = []
        for sid in ids:
            shape = _find_shape(sid)
            if shape is None:
                raise ValueError(f"未找到形状: {sid}")
            b = _get_shape_bounds(shape)
            if b is None:
                raise ValueError(f"无法读取形状 {sid} 的位置信息")
            shapes.append(shape)
            bounds.append(b)

        if reference == "page":
            page_w, page_h = _get_page_size(conn.app.ActiveDocument)
            for shape, b in zip(shapes, bounds):
                if alignment == "left":
                    shape.SetPosition(0, b["y"])
                elif alignment == "center":
                    new_x = (page_w - b["w"]) / 2
                    shape.SetPosition(new_x, b["y"])
                elif alignment == "right":
                    shape.SetPosition(page_w - b["w"], b["y"])
                elif alignment == "top":
                    shape.SetPosition(b["x"], 0)
                elif alignment == "middle":
                    new_y = (page_h - b["h"]) / 2
                    shape.SetPosition(b["x"], new_y)
                elif alignment == "bottom":
                    shape.SetPosition(b["x"], page_h - b["h"])
        else:
            # selection 模式：以第一个形状为基准对齐其他形状
            if len(shapes) < 2:
                raise ValueError("selection 模式至少需要两个形状（或使用 reference='page'）")
            ref_bounds = bounds[0]
            for shape, b in zip(shapes[1:], bounds[1:]):
                if alignment == "left":
                    shape.SetPosition(ref_bounds["x"], b["y"])
                elif alignment == "center":
                    new_x = ref_bounds["center_x"] - b["w"] / 2
                    shape.SetPosition(new_x, b["y"])
                elif alignment == "right":
                    shape.SetPosition(ref_bounds["right"] - b["w"], b["y"])
                elif alignment == "top":
                    shape.SetPosition(b["x"], ref_bounds["y"])
                elif alignment == "middle":
                    new_y = ref_bounds["center_y"] - b["h"] / 2
                    shape.SetPosition(b["x"], new_y)
                elif alignment == "bottom":
                    shape.SetPosition(b["x"], ref_bounds["bottom"] - b["h"])

        return {"shape_count": len(shapes), "alignment": alignment, "reference": reference}

    result = conn.safe_call(_align)
    if result["success"]:
        return ToolResult.ok(f"对齐完成: {alignment} ({reference})", **result["result"])
    return ToolResult.fail(result.get("error", "对齐失败"))


def distribute_shapes(shape_ids: str, direction: str = "horizontal", spacing: float = 0) -> ToolResult:
    """将多个形状等距分布。direction: horizontal/vertical。spacing>0 时使用固定间距，
    否则在最小和最大边界之间均匀分布。shape_ids 为逗号分隔。"""
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW 未连接")

    direction = direction.lower()
    if direction not in ("horizontal", "vertical"):
        return ToolResult.fail("direction 仅支持 'horizontal' 或 'vertical'")

    def _distribute():
        ids = [s.strip() for s in shape_ids.split(",") if s.strip()]
        if len(ids) < 3:
            raise ValueError("分布至少需要三个形状")

        shapes = []
        bounds = []
        for sid in ids:
            shape = _find_shape(sid)
            if shape is None:
                raise ValueError(f"未找到形状: {sid}")
            b = _get_shape_bounds(shape)
            if b is None:
                raise ValueError(f"无法读取形状 {sid} 的位置信息")
            shapes.append(shape)
            bounds.append(b)

        if direction == "horizontal":
            # 按 X 排序
            pairs = sorted(zip(shapes, bounds), key=lambda p: p[1]["x"])
            if spacing > 0:
                # 固定间距，以第一个为起点
                ref_x = pairs[0][1]["x"]
                for i, (shape, b) in enumerate(pairs):
                    new_x = ref_x + i * spacing
                    shape.SetPosition(new_x, b["y"])
            else:
                # 均匀分布：总跨度 / (n-1)
                min_x = pairs[0][1]["x"]
                max_x = pairs[-1][1]["x"] + pairs[-1][1]["w"]
                total_span = max_x - min_x
                if len(pairs) > 1:
                    step = total_span / (len(pairs) - 1)
                else:
                    step = 0
                for i, (shape, b) in enumerate(pairs[1:-1]):
                    target_center_x = min_x + (i + 1) * step - b["w"] / 2
                    shape.SetPosition(target_center_x, b["y"])
        else:
            # 按 Y 排序
            pairs = sorted(zip(shapes, bounds), key=lambda p: p[1]["y"])
            if spacing > 0:
                ref_y = pairs[0][1]["y"]
                for i, (shape, b) in enumerate(pairs):
                    new_y = ref_y + i * spacing
                    shape.SetPosition(b["x"], new_y)
            else:
                min_y = pairs[0][1]["y"]
                max_y = pairs[-1][1]["y"] + pairs[-1][1]["h"]
                total_span = max_y - min_y
                if len(pairs) > 1:
                    step = total_span / (len(pairs) - 1)
                else:
                    step = 0
                for i, (shape, b) in enumerate(pairs[1:-1]):
                    target_center_y = min_y + (i + 1) * step - b["h"] / 2
                    shape.SetPosition(b["x"], target_center_y)

        return {"shape_count": len(shapes), "direction": direction, "spacing": spacing}

    result = conn.safe_call(_distribute)
    if result["success"]:
        return ToolResult.ok(f"分布完成: {direction} ({result['result']['shape_count']}个形状)", **result["result"])
    return ToolResult.fail(result.get("error", "分布失败"))
