# Modified for the CorelDRAW 2019 local fork; see CHANGELOG.md.
"""Signage, business cards and flyers."""

from typing import List
from core.connection import get_connection
from core.models import ToolResult
from core.design_system import get_palette, get_paper_spec
from tools import colors, document, shapes, text
from tools.layout_context import _layout_tool, _require, _created_id, _fill_cmyk
from tools.layout_workflow import inspect_and_export_production


@_layout_tool
def create_banner_design(
    title: str,
    subtitle: str = "",
    cta_text: str = "",
    width_mm: float = 200.0,
    height_mm: float = 80.0,
    palette_name: str = "corporate_navy",
    output_base_name: str = "banner_design",
) -> ToolResult:
    """【通用 Banner / 户外招牌生成】使用 Top-Left 坐标创建现代高对比度门头 / 广告横幅。"""
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW 未连接")

    doc_res = document.create_document(width_mm, height_mm, "mm")
    if not doc_res.success:
        return ToolResult.fail(f"创建 Banner 文档失败: {doc_res.error}")

    palette = get_palette(palette_name)
    c, m, y, k = palette["header_bg"]

    # 背景
    sid = _created_id(shapes.create_rectangle(0, 0, width_mm, height_mm))
    _fill_cmyk(sid, c, m, y, k)
    _require(colors.set_no_outline(sid))

    # 主标题 (top_y=15mm, 白字)
    sid = _created_id(text.create_text_frame(10.0, 15.0, width_mm - 20.0, 25.0, title))
    _require(text.set_text_style(sid, font="Arial", size=24.0, bold=True, alignment="center"))
    _fill_cmyk(sid, 0, 0, 0, 0)

    # 副标题 (top_y=42mm, 白字)
    if subtitle:
        sub_id = _created_id(text.create_text_frame(10.0, 42.0, width_mm - 20.0, 15.0, subtitle))
        _require(text.set_text_style(sub_id, font="Arial", size=12.0, bold=False, alignment="center"))
        _fill_cmyk(sub_id, 0, 0, 0, 0)

    # CTA 按钮
    if cta_text:
        btn_w = 60.0
        btn_x = (width_mm - btn_w) / 2.0
        sid = _created_id(shapes.create_rectangle(btn_x, 58.0, btn_w, 12.0, corner_radius=2))
        _fill_cmyk(sid, 0, 25, 90, 0)  # 金黄
        sid = _created_id(text.create_text_frame(btn_x, 59.5, btn_w, 9.0, cta_text))
        _require(text.set_text_style(sid, font="Arial", size=10.0, bold=True, alignment="center"))
        _fill_cmyk(sid, 0, 0, 0, 100)

    return inspect_and_export_production(
        output_base_name=output_base_name,
        output_dir="output",
        export_pdf_flag=True,
        export_dxf_flag=True,
    )


@_layout_tool
def create_business_card(
    name: str,
    title: str,
    company: str,
    phone: str,
    email: str,
    palette_name: str = "slate_charcoal",
    output_base_name: str = "business_card",
) -> ToolResult:
    """【通用名片/Visiting Card 生成】90x54mm 标准规格， Top-Left 坐标美学对齐。"""
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW 未连接")

    doc_res = document.create_document(90.0, 54.0, "mm")
    if not doc_res.success:
        return ToolResult.fail(f"创建名片文档失败: {doc_res.error}")

    palette = get_palette(palette_name)

    # 左侧装饰条
    sid = _created_id(shapes.create_rectangle(0, 0, 6.0, 54.0))
    c, m, y, k = palette["primary"]
    _fill_cmyk(sid, c, m, y, k)
    _require(colors.set_no_outline(sid))

    # 公司名称 (top_y=8mm)
    sid = _created_id(text.create_text_frame(12.0, 8.0, 70.0, 8.0, company))
    _require(text.set_text_style(sid, font="Arial", size=9.0, bold=True, alignment="left"))
    c, m, y, k = palette["primary"]
    _fill_cmyk(sid, c, m, y, k)

    # 姓名 (top_y=18mm)
    sid = _created_id(text.create_text_frame(12.0, 18.0, 70.0, 10.0, name))
    _require(text.set_text_style(sid, font="Arial", size=14.0, bold=True, alignment="left"))
    c, m, y, k = palette["dark_text"]
    _fill_cmyk(sid, c, m, y, k)

    # 职位 (top_y=28mm)
    sid = _created_id(text.create_text_frame(12.0, 28.0, 70.0, 6.0, title))
    _require(text.set_text_style(sid, font="Arial", size=8.5, bold=False, alignment="left"))
    c, m, y, k = palette["secondary"]
    _fill_cmyk(sid, c, m, y, k)

    # 联系方式 (top_y=36mm)
    contact_str = f"Tel: {phone}\nEmail: {email}"
    sid = _created_id(text.create_text_frame(12.0, 36.0, 70.0, 12.0, contact_str))
    _require(text.set_text_style(sid, font="Arial", size=7.5, alignment="left"))

    return inspect_and_export_production(
        output_base_name=output_base_name,
        output_dir="output",
        export_pdf_flag=True,
        export_dxf_flag=False,
    )


@_layout_tool
def create_flyer_design(
    title: str,
    subtitle: str,
    bullet_points: List[str],
    contact_info: str,
    paper_size: str = "A5",
    palette_name: str = "emerald_green",
    output_base_name: str = "flyer_design",
) -> ToolResult:
    """【通用宣传单页/海报 Flyer 生成】支持 A4/A5 尺寸， Top-Left 结构化块对齐。"""
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW 未连接")

    spec = get_paper_spec(paper_size)
    pw, ph = spec["width"], spec["height"]

    doc_res = document.create_document(pw, ph, "mm")
    if not doc_res.success:
        return ToolResult.fail(f"创建海报文档失败: {doc_res.error}")

    palette = get_palette(palette_name)
    margin = spec["margin"]
    cw = pw - (margin * 2)

    # 顶部 Hero Banner (h=50mm)
    sid = _created_id(shapes.create_rectangle(0, 0, pw, 50.0))
    c, m, y, k = palette["header_bg"]
    _fill_cmyk(sid, c, m, y, k)
    _require(colors.set_no_outline(sid))

    # Hero 主标题 (top_y=12mm, 白字)
    sid = _created_id(text.create_text_frame(margin, 12.0, cw, 18.0, title))
    _require(text.set_text_style(sid, font="Arial", size=20.0, bold=True, alignment="center"))
    _fill_cmyk(sid, 0, 0, 0, 0)

    # Hero 副标题 (top_y=32mm, 白字)
    sid = _created_id(text.create_text_frame(margin, 32.0, cw, 12.0, subtitle))
    _require(text.set_text_style(sid, font="Arial", size=11.0, alignment="center"))
    _fill_cmyk(sid, 0, 0, 0, 0)

    # 中部要点 Bullets (top_y=60mm)
    bullets_text = "\n".join([f"•  {b}" for b in bullet_points])
    sid = _created_id(text.create_text_frame(margin, 60.0, cw, ph - 100.0, bullets_text))
    _require(text.set_text_style(sid, font="Arial", size=11.0, alignment="left"))

    # 底部 Footer Banner
    foot_h = 25.0
    foot_top = ph - foot_h
    sid = _created_id(shapes.create_rectangle(0, foot_top, pw, foot_h))
    c, m, y, k = palette["primary"]
    _fill_cmyk(sid, c, m, y, k)
    _require(colors.set_no_outline(sid))

    sid = _created_id(text.create_text_frame(margin, foot_top + 5.0, cw, 15.0, contact_info))
    _require(text.set_text_style(sid, font="Arial", size=10.0, bold=True, alignment="center"))
    _fill_cmyk(sid, 0, 0, 0, 0)

    return inspect_and_export_production(
        output_base_name=output_base_name,
        output_dir="output",
        export_pdf_flag=True,
        export_dxf_flag=False,
    )
