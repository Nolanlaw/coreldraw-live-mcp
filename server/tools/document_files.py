# Modified for the CorelDRAW 2019 local fork; see CHANGELOG.md.
"""Document creation, path binding, save and close."""

import os
from pathlib import Path
from core.connection import get_connection
from core.models import ToolResult


_CDR_MILLIMETER = 3
_UNIT_MAP = {"mm": _CDR_MILLIMETER, "cm": 4, "inch": 1, "pt": 14, "px": 5}


def _get_page_size(doc):
    """读取当前页面尺寸（mm）"""
    try:
        doc.Unit = _CDR_MILLIMETER
        page = doc.ActivePage
        return page.SizeWidth, page.SizeHeight
    except Exception:
        return 0.0, 0.0


def _get_page(doc, page_index: int):
    """Return a CorelDRAW page by 1-based index."""
    return doc.Pages(page_index)


def open_template(path: str) -> ToolResult:
    """打开 CDR 模板文件。path 为模板文件的绝对路径。"""
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW 未连接")

    def _open():
        import os
        if not os.path.isfile(path):
            raise FileNotFoundError(f"模板文件不存在: {path}")
        doc = conn.app.OpenDocument(path)
        doc.Unit = _CDR_MILLIMETER
        width, height = _get_page_size(doc)
        return {"path": path, "pages": doc.Pages.Count, "width": width, "height": height}

    result = conn.safe_call(_open)
    if result["success"]:
        return ToolResult.ok(f"模板已打开: {path}", **result["result"])
    return ToolResult.fail(result.get("error", "打开模板失败"))


def create_document(width: float, height: float, unit: str = "mm") -> ToolResult:
    """新建指定尺寸的 CorelDRAW 文档。width/height 为文档尺寸，unit 支持 mm/cm/inch/pt/px。"""
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW 未连接")

    def _create():
        doc = conn.app.CreateDocument()
        cdr_unit = _UNIT_MAP.get(unit.lower(), _CDR_MILLIMETER)
        doc.Unit = cdr_unit
        page = doc.ActivePage
        page.SetSize(width, height)
        return {"width": width, "height": height, "unit": unit, "pages": 1}

    result = conn.safe_call(_create)
    if result["success"]:
        return ToolResult.ok(f"新建文档: {width}×{height} {unit}", **result["result"])
    return ToolResult.fail(result.get("error", "创建文档失败"))


def save_document(path: str = "") -> ToolResult:
    """保存当前文档。path 为空时保存到原路径（新文档则自动保存至 output/），指定 path 时自动创建文件夹并另存为。"""
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW 未连接")

    def _save():
        doc = None
        try:
            doc = conn.app.ActiveDocument
        except Exception:
            pass
        
        if doc is None or str(doc) == "None":
            try:
                if conn.app.Documents.Count > 0:
                    doc = conn.app.Documents(1)
            except Exception:
                pass

        if doc is None or str(doc) == "None":
            raise RuntimeError("CorelDRAW 中没有打开的文档，请先新建或打开文档")
        
        target_path = str(path).strip() if path else ""
        if target_path:
            p = Path(target_path)
            if not p.is_absolute():
                project_root = Path(__file__).resolve().parent.parent.parent
                p = project_root / p
            abs_path = str(p.resolve())
            os.makedirs(os.path.dirname(abs_path), exist_ok=True)
            
            saved = False
            try:
                opt = conn.app.CreateStructSaveAsOptions()
                doc.SaveAs(abs_path, opt)
                saved = True
            except Exception:
                pass
            
            if not saved:
                doc.SaveAs(abs_path)
            
            saved_path = str(abs_path)
        else:
            if hasattr(doc, "FilePath") and doc.FilePath:
                doc.Save()
                saved_path = str(os.path.join(doc.FilePath, doc.FileName))
            else:
                project_root = Path(__file__).resolve().parent.parent.parent
                abs_path = str((project_root / "output" / "saved_document.cdr").resolve())
                os.makedirs(os.path.dirname(abs_path), exist_ok=True)
                
                saved = False
                try:
                    opt = conn.app.CreateStructSaveAsOptions()
                    doc.SaveAs(abs_path, opt)
                    saved = True
                except Exception:
                    pass
                
                if not saved:
                    doc.SaveAs(abs_path)
                    
                saved_path = str(abs_path)
        return {"path": saved_path}

    result = conn.safe_call(_save)
    if result["success"]:
        final_path = str(result["result"]["path"])
        return ToolResult.ok(f"文档已保存: {final_path}")
    return ToolResult.fail(result.get("error", "保存文档失败"))






def close_document() -> ToolResult:
    """关闭当前文档。如有未保存修改会提示。"""
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW 未连接")

    def _close():
        doc = conn.app.ActiveDocument
        if not doc:
            raise RuntimeError("没有打开的文档")
        name = doc.FileName or "未命名"
        modified = doc.Modified if hasattr(doc, "Modified") else False
        doc.Close()
        return {"name": name, "had_unsaved_changes": modified}

    result = conn.safe_call(_close)
    if result["success"]:
        info = result["result"]
        msg = f"已关闭: {info['name']}"
        if info.get("had_unsaved_changes"):
            msg += "（如有未保存修改）"
        return ToolResult.ok(msg, **info)
    return ToolResult.fail(result.get("error", "关闭文档失败"))
