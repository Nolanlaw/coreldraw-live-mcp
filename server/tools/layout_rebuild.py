# Modified for the CorelDRAW 2019 local fork; see CHANGELOG.md.
"""Image recreation, re-editing and structured tables."""

import re
from typing import Dict, Any, List, Optional
from core.connection import get_connection
from core.models import ToolResult
from core.design_system import get_palette
from tools import colors, document, shapes, text
from tools.layout_context import (
    _layout_tool, _require, _created_id, _fill_cmyk, _millimeter_drawing, _text_shapes,
)
from tools.layout_workflow import inspect_and_export_production


@_layout_tool
def recreate_design_from_image(
    design_type: str,
    width_mm: float,
    height_mm: float,
    elements_json: List[Dict[str, Any]],
    palette_name: str = "corporate_navy",
    output_base_name: str = "recreated_design",
) -> ToolResult:
    """【通用图像转 editable CDR】解析参考设计图中的元素结构规范 (Header, 文本框, 形状框, 背景饰条)，
    一键自动在 CorelDRAW 中按 Top-Left 坐标精准重建为 100% 可编辑的 CDR 矢量对象。

    Args:
        design_type: "flyer" | "business_card" | "poster" | "certificate" | "banner"
        width_mm: 页面宽度 (mm)
        height_mm: 页面高度 (mm)
        elements_json: 解构出的元素列表 [{"type": "text"|"rect"|"banner", "top_y": 10, "x": 15, "w": 100, "h": 20, "text": "...", "pt": 14}, ...]
        palette_name: 色彩调色板名称
        output_base_name: 输出主文件名

    Returns:
        包含成功状态与导出文件路径的 ToolResult
    """
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW 未连接")

    doc_res = document.create_document(width_mm, height_mm, "mm")
    if not doc_res.success:
        return ToolResult.fail(f"创建文档失败: {doc_res.error}")

    palette = get_palette(palette_name)
    for elem in elements_json:
        etype = elem.get("type", "text")
        top_y = float(elem.get("top_y", 10.0))
        x = float(elem.get("x", 10.0))
        w = float(elem.get("w", 50.0))
        h = float(elem.get("h", 15.0))

        if etype == "text":
            content = str(elem.get("text", ""))
            # Public drawing tools already accept page-top-left coordinates.
            # Passing pre-converted Corel coordinates caused a second Y flip.
            sid = _created_id(text.create_text_frame(x, top_y, w, h, content))
            font_pt = float(elem.get("pt", 10.0))
            bold = bool(elem.get("bold", False))
            align = str(elem.get("align", "left"))
            _require(text.set_text_style(sid, font_size=font_pt, bold=bold, alignment=align))

            # 填充颜色
            fill_color = elem.get("color_cmyk")
            if fill_color:
                c, m, y, k = fill_color
                _fill_cmyk(sid, c, m, y, k)

        elif etype in ("rect", "banner", "shape"):
            sid = _created_id(shapes.create_rectangle(x, top_y, w, h, corner_radius=float(elem.get("radius", 0.0))))
            fill_color = elem.get("color_cmyk", palette["primary"])
            c, m, y, k = fill_color
            _fill_cmyk(sid, c, m, y, k)
            if elem.get("no_outline", True):
                _require(colors.set_no_outline(sid))

    return inspect_and_export_production(
        output_base_name=output_base_name,
        output_dir="output",
        export_pdf_flag=True,
        export_dxf_flag=True,
    )


@_layout_tool
def reedit_active_document(search_text: str, replace_text: str) -> ToolResult:
    """【在已有文档中原地修改文字】查找当前 CorelDRAW 打开文档中的指定文本并原地替换，无需重新生成文件。"""
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW 未连接")

    def _replace():
        doc = conn.app.ActiveDocument
        if not doc:
            raise RuntimeError("没有打开的文档")
        if not search_text:
            raise ValueError("Search text cannot be empty")
        pattern = re.compile(re.escape(search_text), re.IGNORECASE)
        replaced_count = 0
        for page in doc.Pages:
            for shape in _text_shapes(page.Shapes):
                native = shape.Text
                story = getattr(native, "Story", None)
                owner, key = (story, "Text") if hasattr(story, "Text") else (native, "Contents")
                content = getattr(owner, key)
                replacement, matches = pattern.subn(lambda _: replace_text, content)
                if matches:
                    setattr(owner, key, replacement)
                    replaced_count += 1

        return {"replaced": replaced_count, "doc_name": doc.Name}

    result = conn.safe_call(_replace, idempotent=False)
    if result["success"]:
        count = result["result"]["replaced"]
        if count > 0:
            return ToolResult.ok(f"成功在文档 '{result['result']['doc_name']}' 中替换 {count} 处文字: '{search_text}' -> '{replace_text}'")
        else:
            return ToolResult.fail(f"在当前文档中未查找到匹配的文字: '{search_text}'")
    return ToolResult.fail(result.get("error", "替换文字失败"))


@_layout_tool
@_millimeter_drawing
def create_structured_table(
    x: float,
    top_y: float,
    col_widths: List[float],
    row_heights: List[float],
    headers: List[str],
    rows: List[List[str]],
    header_bg_rgb: Optional[List[int]] = None,
    header_text_color_rgb: Optional[List[int]] = None,
    cell_font_size: float = 9.0,
    line_color_rgb: Optional[List[int]] = None,
    special_rows: Optional[Dict[int, Dict[str, Any]]] = None,
) -> ToolResult:
    """【通用结构化表格工具】创建具有自定义列宽、行高、表头样式、隔行变色和特殊行 (如 Holiday 行) 的专业矢量表格。"""
    header_bg_rgb = header_bg_rgb or [45, 35, 75]
    header_text_color_rgb = header_text_color_rgb or [255, 255, 255]
    line_color_rgb = line_color_rgb or [100, 100, 100]
    special_rows = special_rows or {}

    total_w = sum(col_widths)
    num_cols = len(col_widths)
    header_h = row_heights[0] if row_heights else 10.0

    curr_top_y = top_y

    # 1. 创建表头背景和文字
    sid = _created_id(shapes.create_rectangle(x, curr_top_y, total_w, header_h))
    _require(colors.set_fill_rgb(header_bg_rgb[0], header_bg_rgb[1], header_bg_rgb[2], sid))

    curr_x = x
    for col_i, h_text in enumerate(headers):
        cw = col_widths[col_i] if col_i < num_cols else 20.0
        sid = _created_id(text.create_text_frame(curr_x + 1.0, curr_top_y + 1.0, cw - 2.0, header_h - 2.0, h_text))
        _require(text.set_text_font_and_size(sid, font_name="Times New Roman", font_size=cell_font_size + 1.0, bold=True, r=header_text_color_rgb[0], g=header_text_color_rgb[1], b=header_text_color_rgb[2]))
        _require(text.set_text_alignment(sid, align_h="center", align_v="middle"))
        curr_x += cw

    curr_top_y += header_h

    # 2. 循环创建数据行
    for row_i, row_data in enumerate(rows):
        rh = row_heights[row_i + 1] if (row_i + 1) < len(row_heights) else 12.0

        if row_i in special_rows:
            spec = special_rows[row_i]
            r_bg_rgb = spec.get("bg_rgb", [255, 230, 235])
            r_text_rgb = spec.get("text_rgb", [200, 20, 20])
            r_text = spec.get("text", " ".join(row_data))
            
            sid = _created_id(shapes.create_rectangle(x, curr_top_y, total_w, rh))
            _require(colors.set_fill_rgb(r_bg_rgb[0], r_bg_rgb[1], r_bg_rgb[2], sid))

            sid = _created_id(text.create_text_frame(x + 2.0, curr_top_y + 1.0, total_w - 4.0, rh - 2.0, r_text))
            _require(text.set_text_font_and_size(sid, font_name="Times New Roman", font_size=cell_font_size + 2.0, bold=True, r=r_text_rgb[0], g=r_text_rgb[1], b=r_text_rgb[2]))
            _require(text.set_text_alignment(sid, align_h="center", align_v="middle"))
        else:
            curr_x = x
            for col_i, cell_text in enumerate(row_data):
                cw = col_widths[col_i] if col_i < num_cols else 20.0
                sid = _created_id(shapes.create_rectangle(curr_x, curr_top_y, cw, rh))
                _require(colors.set_no_fill(sid))
                _require(colors.set_outline(shape_id=sid, width=0.2, color=",".join(map(str, line_color_rgb)),
                                            color_mode="RGB"))

                align_h = "left" if col_i == 3 else "center"
                sid = _created_id(text.create_text_frame(curr_x + 1.0, curr_top_y + 1.0, cw - 2.0, rh - 2.0, cell_text))
                _require(text.set_text_font_and_size(sid, font_name="Times New Roman", font_size=cell_font_size, bold=False, r=30, g=30, b=30))
                _require(text.set_text_alignment(sid, align_h=align_h, align_v="middle"))
                curr_x += cw

        curr_top_y += rh

    return ToolResult.ok(f"结构化表格创建成功: {len(rows)} 行 × {num_cols} 列", x=x, top_y=top_y, total_width=total_w, total_height=curr_top_y - top_y)
