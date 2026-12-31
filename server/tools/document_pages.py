# Modified for the CorelDRAW 2019 local fork; see CHANGELOG.md.
"""Pages, dimensions and guides."""

from core.connection import get_connection
from core.models import ToolResult
from tools.document_files import _CDR_MILLIMETER, _get_page_size, _get_page


def add_page() -> ToolResult:
    """在当前文档末尾添加一个新页面，并激活它。"""
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW 未连接")

    def _add():
        doc = conn.app.ActiveDocument
        if not doc:
            raise RuntimeError("没有打开的文档")
        doc.AddPages(1)
        page = doc.Pages.Last
        page.Activate()
        width, height = _get_page_size(doc)
        return {"page_index": page.Index, "total_pages": doc.Pages.Count, "width": width, "height": height}

    result = conn.safe_call(_add)
    if result["success"]:
        return ToolResult.ok("已添加新页面", **result["result"])
    return ToolResult.fail(result.get("error", "添加页面失败"))


def set_page_size(width: float, height: float) -> ToolResult:
    """修改当前页面尺寸（mm）。"""
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW 未连接")

    def _set():
        doc = conn.app.ActiveDocument
        if not doc:
            raise RuntimeError("没有打开的文档")
        doc.Unit = _CDR_MILLIMETER
        page = doc.ActivePage
        page.SetSize(width, height)
        return {"width": width, "height": height, "unit": "mm"}

    result = conn.safe_call(_set)
    if result["success"]:
        return ToolResult.ok(f"页面尺寸已设为: {width}×{height} mm", **result["result"])
    return ToolResult.fail(result.get("error", "设置页面尺寸失败"))


def add_guideline(position: float, orientation: str = "horizontal") -> ToolResult:
    """在当前页面添加辅助线。position 为辅助线位置（mm），orientation 为 horizontal 或 vertical。"""
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW 未连接")

    def _add():
        doc = conn.app.ActiveDocument
        if not doc:
            raise RuntimeError("没有打开的文档")
        doc.Unit = _CDR_MILLIMETER
        page = doc.ActivePage
        orientation_lower = orientation.lower()
        if orientation_lower not in ("horizontal", "vertical"):
            raise ValueError("orientation 必须是 horizontal 或 vertical")

        try:
            if orientation_lower == "horizontal":
                guide = page.ActiveLayer.CreateGuide(0, position, page.SizeWidth, position)
            else:
                guide = page.ActiveLayer.CreateGuide(position, 0, position, page.SizeHeight)
        except Exception:
            try:
                guides = page.Guides
                if orientation_lower == "horizontal":
                    guide = guides.Add(position, 0)
                else:
                    guide = guides.Add(position, 90)
            except Exception:
                raise RuntimeError(f"无法添加 {orientation} 辅助线")

        data = {"position": position, "orientation": orientation_lower}
        try:
            data["shape_id"] = str(guide.StaticID)
        except Exception:
            pass
        return data

    result = conn.safe_call(_add)
    if result["success"]:
        return ToolResult.ok(f"已添加 {orientation} 辅助线: {position} mm", **result["result"])
    return ToolResult.fail(result.get("error", "添加辅助线失败"))


def switch_page(page_index: int) -> ToolResult:
    """切换到指定页面。page_index 为页码（从 1 起）。"""
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW 未连接")

    def _switch():
        doc = conn.app.ActiveDocument
        if not doc:
            raise RuntimeError("没有打开的文档")
        if page_index < 1 or page_index > doc.Pages.Count:
            raise ValueError(f"页码 {page_index} 超出范围（1-{doc.Pages.Count}）")
        page = _get_page(doc, page_index)
        page.Activate()
        doc.Unit = _CDR_MILLIMETER
        width, height = _get_page_size(doc)
        return {"page_index": page_index, "width": width, "height": height}

    result = conn.safe_call(_switch)
    if result["success"]:
        return ToolResult.ok(f"已切换到第 {page_index} 页", **result["result"])
    return ToolResult.fail(result.get("error", "切换页面失败"))


def delete_page(page_index: int) -> ToolResult:
    """删除指定页面。page_index 为页码（从 1 起）。"""
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW 未连接")

    def _delete():
        doc = conn.app.ActiveDocument
        if not doc:
            raise RuntimeError("没有打开的文档")
        if doc.Pages.Count <= 1:
            raise RuntimeError("无法删除最后一页")
        if page_index < 1 or page_index > doc.Pages.Count:
            raise ValueError(f"页码 {page_index} 超出范围（1-{doc.Pages.Count}）")
        page = _get_page(doc, page_index)
        page.Delete()
        return {"remaining_pages": doc.Pages.Count}

    result = conn.safe_call(_delete)
    if result["success"]:
        return ToolResult.ok(f"已删除第 {page_index} 页，剩余 {result['result']['remaining_pages']} 页", **result["result"])
    return ToolResult.fail(result.get("error", "删除页面失败"))
