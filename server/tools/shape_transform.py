# Modified for the CorelDRAW 2019 local fork; see CHANGELOG.md.
"""Positioning, boolean, grouping and transforms."""

from core.connection import get_connection
from core.models import ToolResult
from tools.shape_lookup import _static_id, _create_shape_range, _find_shape, _Z_ORDER_ACTIONS


def set_shape_size(shape_id: str, width: float, height: float) -> ToolResult:
    """设置形状的精确尺寸（mm）。"""
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW 未连接")

    def _set():
        shape = _find_shape(shape_id)
        if shape is None:
            raise ValueError(f"未找到形状: {shape_id}")
        shape.SetSize(width, height)
        return {"shape_id": shape_id, "width": width, "height": height}

    result = conn.safe_call(_set)
    if result["success"]:
        return ToolResult.ok(f"形状尺寸已设为: {width}×{height} mm", **result["result"])
    return ToolResult.fail(result.get("error", "设置尺寸失败"))


def set_shape_position(shape_id: str, x: float, y: float) -> ToolResult:
    """设置形状的位置（mm）。"""
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW 未连接")

    def _set():
        shape = _find_shape(shape_id)
        if shape is None:
            raise ValueError(f"未找到形状: {shape_id}")
        shape.SetPosition(x, y)
        return {"shape_id": shape_id, "x": x, "y": y}

    result = conn.safe_call(_set)
    if result["success"]:
        return ToolResult.ok(f"形状移至: ({x}, {y})", **result["result"])
    return ToolResult.fail(result.get("error", "设置位置失败"))


_BOOLEAN_OPS = {"union": "Weld", "intersect": "Intersect", "subtract": "Trim"}


def boolean_operation(shape_ids: str, operation: str) -> ToolResult:
    """兼容入口：两个形状的 union/intersect/subtract；保留两个输入。建议使用事务接口。"""
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW 未连接")

    if operation not in _BOOLEAN_OPS:
        return ToolResult.fail(f"不支持的布尔运算: {operation}，可选: {', '.join(_BOOLEAN_OPS.keys())}")

    def _operate():
        ids = [s.strip() for s in shape_ids.split(",") if s.strip()]
        if len(ids) != 2 or ids[0] == ids[1]:
            raise ValueError("布尔运算需要两个不同的形状")
        selected = []
        for sid in ids:
            shape = _find_shape(sid)
            if shape is None:
                raise ValueError(f"未找到形状: {sid}")
            selected.append(shape)
        output = getattr(selected[0], _BOOLEAN_OPS[operation])(selected[1], True, True)
        if output is None:
            raise RuntimeError("CorelDRAW 未返回布尔结果")
        return {"operation": operation, "input_ids": ids, "shape_id": _static_id(output), "result": "success"}

    result = conn.safe_call(_operate)
    if result["success"]:
        return ToolResult.ok(f"布尔运算完成: {operation}", **result["result"])
    return ToolResult.fail(result.get("error", "布尔运算失败"))


def convert_to_curves(shape_id: str) -> ToolResult:
    """将形状转换为曲线（印前必须操作）。"""
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW 未连接")

    def _convert():
        shape = _find_shape(shape_id)
        if shape is None:
            raise ValueError(f"未找到形状: {shape_id}")
        shape.ConvertToCurves()
        return {"shape_id": shape_id, "converted": True}

    result = conn.safe_call(_convert)
    if result["success"]:
        return ToolResult.ok(f"已转曲: {shape_id}", **result["result"])
    return ToolResult.fail(result.get("error", "转曲失败"))


def group_shapes(shape_ids: str) -> ToolResult:
    """将多个形状组合为一个群组。shape_ids 为逗号分隔的 ID 列表。"""
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW 未连接")

    def _group():
        ids = [s.strip() for s in shape_ids.split(",") if s.strip()]
        if len(ids) < 2:
            raise ValueError("至少需要两个形状才能组合")
        selected = []
        for sid in ids:
            shape = _find_shape(sid)
            if shape is None:
                raise ValueError(f"未找到形状: {sid}")
            selected.append(shape)
        group = _create_shape_range(selected).Group()
        return {"group_id": _static_id(group), "member_count": len(ids), "member_ids": ids}

    result = conn.safe_call(_group)
    if result["success"]:
        return ToolResult.ok(f"已组合 {result['result']['member_count']} 个形状", **result["result"])
    return ToolResult.fail(result.get("error", "组合失败"))


def set_z_order(shape_id: str, action: str) -> ToolResult:
    """控制形状的层级顺序。action: front(置顶)/back(置底)/forward(上移一层)/backward(下移一层)。"""
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW 未连接")

    action = action.lower()
    if action not in _Z_ORDER_ACTIONS:
        return ToolResult.fail(f"不支持的层级操作: {action}，可选: {', '.join(sorted(_Z_ORDER_ACTIONS))}")

    def _order():
        shape = _find_shape(shape_id)
        if shape is None:
            raise ValueError(f"未找到形状: {shape_id}")
        if action == "front":
            shape.OrderToFront()
        elif action == "back":
            shape.OrderToBack()
        elif action == "forward":
            shape.OrderForwardOne()
        elif action == "backward":
            shape.OrderBackOne()
        return {"shape_id": shape_id, "action": action}

    result = conn.safe_call(_order)
    if result["success"]:
        action_names = {"front": "置顶", "back": "置底", "forward": "上移一层", "backward": "下移一层"}
        return ToolResult.ok(f"层级调整: {shape_id} → {action_names.get(action, action)}", **result["result"])
    return ToolResult.fail(result.get("error", "层级操作失败"))


def delete_shape(shape_id: str) -> ToolResult:
    """删除指定的形状。"""
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW 未连接")

    def _delete():
        shape = _find_shape(shape_id)
        if shape is None:
            raise ValueError(f"未找到形状: {shape_id}")
        name = shape.Name or shape_id
        shape.Delete()
        return {"shape_id": shape_id, "name": name, "deleted": True}

    result = conn.safe_call(_delete)
    if result["success"]:
        return ToolResult.ok(f"已删除: {result['result']['name']}", **result["result"])
    return ToolResult.fail(result.get("error", "删除形状失败"))


def rotate_shape(shape_id: str, angle: float, center_x: float = 0, center_y: float = 0) -> ToolResult:
    """旋转形状。angle 为旋转角度（度，正值逆时针），center_x/center_y 为旋转中心（0=形状自身中心）。"""
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW 未连接")

    def _rotate():
        shape = _find_shape(shape_id)
        if shape is None:
            raise ValueError(f"未找到形状: {shape_id}")
        old_angle = 0.0
        try:
            old_angle = shape.RotationAngle
        except Exception:
            pass
        if center_x != 0 or center_y != 0:
            try:
                # 尝试设置旋转中心（CorelDRAW X6+ 支持）
                shape.RotationCenterX = center_x
                shape.RotationCenterY = center_y
            except Exception:
                pass
        shape.RotationAngle = angle
        return {"shape_id": shape_id, "angle": angle, "old_angle": round(old_angle, 2)}

    result = conn.safe_call(_rotate)
    if result["success"]:
        return ToolResult.ok(f"形状已旋转: {shape_id} → {angle}°", **result["result"])
    return ToolResult.fail(result.get("error", "旋转失败"))


def ungroup_shapes(shape_id: str, recursive: bool = False) -> ToolResult:
    """取消群组。shape_id 为群组形状的 ID；recursive=True 时递归取消全部子群组。"""
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW 未连接")

    def _ungroup():
        shape = _find_shape(shape_id)
        if shape is None:
            raise ValueError(f"未找到形状: {shape_id}")
        # 检查是否为群组
        try:
            is_group = shape.Type == 7  # cdrGroupShape
        except Exception:
            is_group = False
        if not is_group:
            # duck-type：尝试读取子形状
            try:
                _ = shape.Shapes
                is_group = True
            except Exception:
                pass
        if not is_group:
            raise ValueError(f"形状 {shape_id} 不是一个群组")

        if recursive:
            try:
                shape.UngroupAll()
            except Exception:
                shape.Ungroup()
        else:
            shape.Ungroup()
        return {"shape_id": shape_id, "recursive": recursive, "ungrouped": True}

    result = conn.safe_call(_ungroup)
    if result["success"]:
        detail = "递归取消群组" if recursive else "取消群组"
        return ToolResult.ok(f"{detail}: {shape_id}", **result["result"])
    return ToolResult.fail(result.get("error", "取消群组失败"))


def scale_shape(shape_id: str, scale_x: float, scale_y: float = 0, keep_proportion: bool = False) -> ToolResult:
    """等比/非等比缩放形状。scale_x 为 X 方向缩放因子（1.0=原尺寸，2.0=放大一倍）。
    scale_y 为 Y 方向缩放因子，为 0 时与 scale_x 相同（等比）。
    keep_proportion=True 时忽略 scale_y 强制等比缩放。"""
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW 未连接")

    if scale_x <= 0:
        return ToolResult.fail(f"缩放因子必须大于 0，当前 scale_x={scale_x}")

    scale_y = scale_y if scale_y > 0 else scale_x

    def _scale():
        shape = _find_shape(shape_id)
        if shape is None:
            raise ValueError(f"未找到形状: {shape_id}")
        old_w = shape.SizeWidth
        old_h = shape.SizeHeight
        new_w = old_w * scale_x
        new_h = old_h * (scale_x if keep_proportion else scale_y)
        # 保持中心点不变缩放
        cx = shape.PositionX + old_w / 2
        cy = shape.PositionY + old_h / 2
        shape.SetSize(new_w, new_h)
        shape.SetPosition(cx - new_w / 2, cy - new_h / 2)
        return {
            "shape_id": shape_id,
            "scale_x": scale_x,
            "scale_y": scale_x if keep_proportion else scale_y,
            "old_size": {"width": round(old_w, 2), "height": round(old_h, 2)},
            "new_size": {"width": round(new_w, 2), "height": round(new_h, 2)},
        }

    result = conn.safe_call(_scale)
    if result["success"]:
        r = result["result"]
        return ToolResult.ok(
            f"缩放: {r['old_size']['width']}×{r['old_size']['height']} "
            f"→ {r['new_size']['width']}×{r['new_size']['height']}",
            **r,
        )
    return ToolResult.fail(result.get("error", "缩放失败"))


# ========== P1 增强工具 ==========
