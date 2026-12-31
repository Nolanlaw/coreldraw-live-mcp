# Modified for the CorelDRAW 2019 local fork; see CHANGELOG.md.
"""Selection and powerclip."""

from core.connection import get_connection
from core.models import ToolResult
from tools.shape_lookup import _create_shape_range, _find_shape, _shape_info


def select_shapes(by_type: str = "", by_layer: str = "", by_name_pattern: str = "") -> ToolResult:
    """按条件选择形状并返回匹配的形状列表。
    by_type: rectangle/ellipse/curve/text/bitmap/group 等
    by_layer: 图层名称
    by_name_pattern: 名称包含此字符串的形状

    不修改 CorelDRAW 中的实际选中状态，只返回匹配列表供其他工具使用。"""
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW 未连接")

    _TYPE_MAP = {
        "rectangle": 1, "ellipse": 2, "curve": 4, "text": 3,
        "bitmap": 6, "group": 7, "line": 1, "polygon": 5,
    }

    def _select():
        doc = conn.app.ActiveDocument
        if not doc:
            raise RuntimeError("没有打开的文档")
        page = doc.ActivePage
        matched = []

        for s in page.Shapes:
            # 按图层过滤
            if by_layer:
                try:
                    if s.Layer.Name != by_layer:
                        continue
                except Exception:
                    continue

            # 按类型过滤
            if by_type:
                type_lower = by_type.lower()
                expected = _TYPE_MAP.get(type_lower, -1)
                try:
                    if expected >= 0 and s.Type != expected:
                        continue
                except Exception:
                    continue

            # 按名称模式过滤
            if by_name_pattern:
                try:
                    name = s.Name or ""
                    if by_name_pattern.lower() not in name.lower():
                        continue
                except Exception:
                    continue

            # 提取形状信息
            info = _shape_info(s)
            info["shape_id"] = ""
            try:
                info["shape_id"] = str(s.StaticID)
            except Exception:
                pass
            try:
                info["layer"] = s.Layer.Name
            except Exception:
                info["layer"] = ""
            matched.append(info)

        return {"count": len(matched), "shapes": matched, "criteria": {
            "by_type": by_type, "by_layer": by_layer, "by_name_pattern": by_name_pattern,
        }}

    result = conn.safe_call(_select)
    if result["success"]:
        r = result["result"]
        criteria_parts = []
        if by_type:
            criteria_parts.append(f"类型={by_type}")
        if by_layer:
            criteria_parts.append(f"图层={by_layer}")
        if by_name_pattern:
            criteria_parts.append(f"名称包含'{by_name_pattern}'")
        return ToolResult.ok(f"找到 {r['count']} 个匹配形状 ({', '.join(criteria_parts)})", **r)
    return ToolResult.fail(result.get("error", "选择形状失败"))


def powerclip(content_shape_id: str, container_shape_id: str) -> ToolResult:
    """将 content 形状放入 container 形状内（PowerClip）。
    类似于 AI 的剪切蒙版，用于将图案/文字限制在特定区域内。"""
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW 未连接")

    def _clip():
        content = _find_shape(content_shape_id)
        if content is None:
            raise ValueError(f"未找到内容形状: {content_shape_id}")
        container = _find_shape(container_shape_id)
        if container is None:
            raise ValueError(f"未找到容器形状: {container_shape_id}")

        placed = False
        for method in (
            lambda: content.AddToPowerClip(container, -2),
            lambda: _create_shape_range([content]).AddToPowerClip(container, -2),
            lambda: content.CreatePowerClip(container),
            lambda: container.PowerClip.Place(content),
            lambda: conn.app.ActiveDocument.CreatePowerClip(content, container),
        ):
            try:
                method()
                placed = True
                break
            except Exception:
                continue

        if not placed:
            raise RuntimeError("当前 CorelDRAW 版本不支持已知的 PowerClip API")

        return {
            "content_id": content_shape_id,
            "container_id": container_shape_id,
            "powerclip_created": True,
        }

    result = conn.safe_call(_clip)
    if result["success"]:
        return ToolResult.ok(
            f"PowerClip: {content_shape_id} → {container_shape_id}",
            **result["result"],
        )
    return ToolResult.fail(result.get("error", "PowerClip 操作失败"))
