# Modified for the CorelDRAW 2019 local fork; see CHANGELOG.md.
"""Invoice headers, item grid and totals."""

from typing import Dict, Any, List
from core.connection import get_connection
from core.models import ToolResult
from core.design_system import get_palette, get_paper_spec
from tools import colors, document, shapes, text
from tools.layout_context import _layout_tool, _require, _created_id, _fill_cmyk
from tools.layout_workflow import plan_design_layout, apply_visual_styling, inspect_and_export_production


@_layout_tool
def create_smart_invoice(
    store_name: str,
    invoice_number: str,
    date_str: str,
    bill_to_name: str,
    bill_to_address: str,
    items: List[Dict[str, Any]],
    tax_rate_percent: float = 5.0,
    palette_name: str = "corporate_navy",
    output_pdf_path: str = "",
    output_dxf_path: str = "",
    output_preview_path: str = "",
) -> ToolResult:
    """【智能 A4 账单/发票一键生成】使用 Top-Left 坐标自适应排版，表头在上、清单在中间、总额在右下，支持自动算税。

    Args:
        store_name: 店铺/公司名称 (如 "GadgetZone Mobile Store")
        invoice_number: 发票编号 (如 "INV-2041")
        date_str: 日期字符串 (如 "28/07/2026")
        bill_to_name: 客户姓名 (如 "Rahul Sharma")
        bill_to_address: 客户地址/电话 (如 "+91 90000 11122, Mumbai")
        items: 商品列表 [{"description": "Mobile Back Cover", "qty": 3, "price": 150}, ...]
        tax_rate_percent: 税率百分比 (如 5.0 表示 5%)
        palette_name: "corporate_navy" | "slate_charcoal" | "emerald_green"
        output_pdf_path: PDF 导出路径
        output_dxf_path: DXF 导出路径
        output_preview_path: PNG 预览图路径

    Returns:
        包含成功状态与导出文件路径的 ToolResult
    """
    planned = plan_design_layout("invoice", "A4", len(items))
    if not planned.success:
        return planned
    layout = planned.data["layout"]
    blocks = layout["blocks"]
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW 未连接")

    # 1. 创建 A4 文档 (210×297 mm)
    doc_res = document.create_document(layout["page_width"], layout["page_height"], "mm")
    if not doc_res.success:
        return ToolResult.fail(f"创建 A4 文档失败: {doc_res.error}")

    spec = get_paper_spec("A4")
    margin = layout["margin"]
    content_w = layout["content_width"]
    palette = get_palette(palette_name)

    # 2. 顶部 Header Banner (Top-Left: top_y=0, h=45mm)
    _require(apply_visual_styling(palette_name=palette_name, show_diagonal_banner=True))

    _invoice_header(blocks, margin, spec, store_name, bill_to_name, bill_to_address, invoice_number, date_str)
    subtotal = _invoice_rows(blocks, margin, content_w, palette, spec, items)
    _invoice_totals(blocks["totals_box"], palette, subtotal, tax_rate_percent)

    # 8. 印前质检与导出
    return inspect_and_export_production(
        output_base_name=invoice_number,
        output_dir="output",
        export_pdf_flag=True,
        export_dxf_flag=True,
        output_pdf_path=output_pdf_path,
        output_dxf_path=output_dxf_path,
        output_preview_path=output_preview_path,
    )


def _invoice_header(blocks, margin, spec, store_name, bill_to_name, bill_to_address, invoice_number, date_str):
    # 3. 顶部 Header 文字 (白色字体，高清对比度，无重叠)
    # 店铺名称 (top_y=10mm)
    sid = _created_id(text.create_text_frame(margin, blocks["store_title"]["top_y"], blocks["store_title"]["w"], 15.0, store_name))
    _require(text.set_text_style(sid, font="Arial", size=18.0, bold=True, alignment="left"))
    _fill_cmyk(sid, 0, 0, 0, 0)  # 纯白文字

    # 店铺 Slogan / 感谢短句 (top_y=27mm，在店铺名下方，绝对不重叠)
    sub_title = f"Thank you for shopping with {store_name}!"
    sub_id = _created_id(text.create_text_frame(margin, 27.0, 110.0, 10.0, sub_title))
    _require(text.set_text_style(sub_id, font="Arial", size=8.5, bold=False, alignment="left"))
    _fill_cmyk(sub_id, 0, 0, 0, 0)  # 纯白文字

    # "INVOICE" 大字 (top_y=10mm，靠右)
    iid = _created_id(text.create_text_frame(blocks["doc_label"]["x"], blocks["doc_label"]["top_y"], blocks["doc_label"]["w"], 15.0, "INVOICE"))
    _require(text.set_text_style(iid, font="Arial", size=18.0, bold=True, alignment="right"))
    _fill_cmyk(iid, 0, 0, 0, 0)  # 纯白文字

    # 4. 客户信息与单号
    # Bill To 块
    bill_text = f"Bill To:\n{bill_to_name}\n{bill_to_address}"
    sid = _created_id(text.create_text_frame(margin, blocks["meta_info"]["top_y"], 100.0, 25.0, bill_text))
    _require(text.set_text_style(sid, font="Arial", size=spec["body_pt"], alignment="left"))

    # Invoice No / Date 块 (靠右)
    meta_text = f"Invoice No: {invoice_number}\nDate: {date_str}"
    sid = _created_id(text.create_text_frame(margin + 100.0, blocks["meta_info"]["top_y"], 80.0, 20.0, meta_text))
    _require(text.set_text_style(sid, font="Arial", size=spec["body_pt"], alignment="right"))


def _invoice_rows(blocks, margin, content_w, palette, spec, items):
    # 5. 表头
    th_y = blocks["table_header"]["top_y"]
    th_h = blocks["table_header"]["h"]
    # 表头背景块
    sid = _created_id(shapes.create_rectangle(margin, th_y, content_w, th_h))
    c, m, y, k = palette["primary"]
    _fill_cmyk(sid, c, m, y, k)

    # 表头文字 (纯白文字)
    cols = [
        ("Description", margin + 3.0, 95.0, "left"),
        ("Qty", margin + 105.0, 20.0, "center"),
        ("Price", margin + 130.0, 23.0, "right"),
        ("Total", margin + 155.0, 22.0, "right"),
    ]
    for title, cx, cw, align in cols:
        cid = _created_id(text.create_text_frame(cx, th_y + 1.5, cw, th_h - 3.0, title))
        _require(text.set_text_style(cid, font="Arial", size=spec["table_header_pt"], bold=True, alignment=align))
        _fill_cmyk(cid, 0, 0, 0, 0)  # 纯白文字

    # 6. 商品明细使用规划中的行高和起点
    subtotal = 0.0
    cur_y = blocks["table_start_y"]
    row_h = blocks["row_height"]

    for item in items:
        desc = str(item.get("description", ""))
        qty = int(item.get("qty", 1))
        price = float(item.get("price", 0.0))
        item_total = qty * price
        subtotal += item_total

        # 行下划细线
        _require(shapes.create_line(margin, cur_y + row_h, margin + content_w, cur_y + row_h))

        # 单元格文字
        row_cells = [
            (desc, margin + 3.0, 95.0, "left"),
            (str(qty), margin + 105.0, 20.0, "center"),
            (f"Rs. {price:.0f}", margin + 130.0, 23.0, "right"),
            (f"Rs. {item_total:.0f}", margin + 155.0, 22.0, "right"),
        ]
        for val, cx, cw, align in row_cells:
            sid = _created_id(text.create_text_frame(cx, cur_y + 1.5, cw, row_h - 3.0, val))
            _require(text.set_text_style(sid, font="Arial", size=spec["body_pt"], alignment=align))

        cur_y += row_h
    return subtotal


def _invoice_totals(totals, palette, subtotal, tax_rate_percent):
    # 7. 结算汇总框 Totals Box (在表格下方右侧)
    tax_amt = subtotal * (tax_rate_percent / 100.0)
    grand_total = subtotal + tax_amt

    tot_y, tot_w, tot_x = totals["top_y"], totals["w"], totals["x"]

    totals_text = (
        f"Subtotal:   Rs. {subtotal:.2f}\n"
        f"Tax ({tax_rate_percent:.0f}%):   Rs. {tax_amt:.2f}\n"
        f"TOTAL:   Rs. {grand_total:.2f}"
    )

    # 结算框背景与边框
    sid = _created_id(shapes.create_rectangle(tot_x, tot_y, tot_w, totals["h"], corner_radius=2))
    c, m, y, k = palette["bg_light"]
    _fill_cmyk(sid, c, m, y, k)
    c, m, y, k = palette["primary"]
    _require(colors.set_outline_cmyk(sid, c, m, y, k, width=0.5))

    sid = _created_id(text.create_text_frame(tot_x + 4.0, tot_y + 3.0, tot_w - 8.0, totals["h"] - 6.0, totals_text))
    _require(text.set_text_style(sid, font="Arial", size=10.5, bold=True, alignment="right"))
