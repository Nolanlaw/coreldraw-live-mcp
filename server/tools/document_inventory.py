# Modified for the CorelDRAW 2019 local fork; see CHANGELOG.md.
"""Document summary and text enumeration."""

from core.connection import get_connection
from core.models import ToolResult
from core.constants import cdr
from tools.document_files import _CDR_MILLIMETER, _get_page_size, _get_page


def get_document_info() -> ToolResult:
    """获取当前文档的状态信息：路径、页数、尺寸、形状数等。"""
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW 未连接")

    def _info():
        doc = conn.app.ActiveDocument
        if not doc:
            raise RuntimeError("没有打开的文档")
        doc.Unit = _CDR_MILLIMETER
        page = doc.ActivePage
        width, height = _get_page_size(doc)

        shapes_count = 0
        text_shapes = 0
        try:
            shapes = page.Shapes
            shapes_count = shapes.Count
            for s in shapes:
                if s.Type == cdr("cdrTextShape"):
                    text_shapes += 1
        except Exception:
            pass

        layers_info = []
        try:
            for layer in page.Layers:
                layers_info.append({
                    "name": layer.Name,
                    "visible": layer.Visible if hasattr(layer, "Visible") else True,
                    "editable": layer.Editable if hasattr(layer, "Editable") else True,
                })
        except Exception:
            pass

        return {
            "name": doc.FileName or "未命名",
            "path": doc.FilePath or "",
            "pages": doc.Pages.Count,
            "current_page": page.Index,
            "width": round(width, 2),
            "height": round(height, 2),
            "unit": "mm",
            "shapes_count": shapes_count,
            "text_shapes_count": text_shapes,
            "layers": layers_info,
        }

    result = conn.safe_call(_info)
    if result["success"]:
        return ToolResult.ok("文档信息获取成功", **result["result"])
    return ToolResult.fail(result.get("error", "获取文档信息失败"))


def list_all_text_shapes(page_index: int = 0, content_preview_len: int = 40) -> ToolResult:
    """列出当前文档指定页面的所有文字形状。
    返回每个形状的 name、shape_id、text_type（artistic/paragraph/curve）、
    writable（是否可通过 set_text_content 写入）、content_preview，
    以及位置和尺寸（x、y、width、height，单位 mm）。
    page_index=0 表示当前页，其他值为页码（从 1 起）。
    用于在批量合并前确认标题栏/占位符形状的真实 ID、位置和可写状态。
    """
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW 未连接")

    def _list():
        doc = conn.app.ActiveDocument
        if not doc:
            raise RuntimeError("没有打开的文档")
        if page_index == 0:
            page = doc.ActivePage
        else:
            page = _get_page(doc, page_index)

        items = []
        for s in page.Shapes:
            # Native curves can expose a Text interface even after conversion.
            if s.Type != cdr("cdrTextShape"):
                continue

            item = {"name": "", "shape_id": "", "text_type": "unknown",
                    "writable": False, "content_preview": "",
                    "x": 0.0, "y": 0.0, "width": 0.0, "height": 0.0}
            try:
                item["name"] = s.Name or ""
            except Exception:
                pass
            try:
                item["shape_id"] = str(s.StaticID)
            except Exception:
                pass
            try:
                item["x"] = round(s.PositionX, 2)
                item["y"] = round(s.PositionY, 2)
                item["width"] = round(s.SizeWidth, 2)
                item["height"] = round(s.SizeHeight, 2)
            except Exception:
                pass

            # 区分美术字 / 段落文字 / 已转曲
            try:
                t = s.Text
                story_txt = ""
                try:
                    story_txt = str(t.Story.Text)
                except Exception:
                    try:
                        story_txt = str(t.Contents)
                    except Exception:
                        pass

                item["writable"] = True
                item["content_preview"] = (story_txt[:content_preview_len] + "…"
                                           if len(story_txt) > content_preview_len else story_txt)
                try:
                    item["text_type"] = "paragraph" if t.Type == 1 else "artistic"
                except Exception:
                    item["text_type"] = "artistic"
            except Exception:
                item["text_type"] = "curve"  # 已转曲，不可写
                item["writable"] = False


            items.append(item)

        writable = sum(1 for x in items if x["writable"])
        return {"page": page.Index, "total": len(items),
                "writable": writable, "shapes": items}

    result = conn.safe_call(_list)
    if result["success"]:
        r = result["result"]
        return ToolResult.ok(
            f"第{r['page']}页共 {r['total']} 个文字形状，{r['writable']} 个可写入",
            **r,
        )
    return ToolResult.fail(result.get("error", "列举文字形状失败"))
