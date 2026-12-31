# Modified for the CorelDRAW 2019 local fork; see CHANGELOG.md.
"""Physical page plans, visual styling and publication."""

from pathlib import Path
from core.connection import get_connection
from core.models import ToolResult
from core.design_system import get_palette, get_paper_spec
from tools import colors, export, preflight, shapes
from tools.layout_context import (
    _layout_tool, _require, _created_id, _fill_cmyk, _millimeter_drawing, _check_frame_overflow,
)


def _invoice_blocks(spec, count):
    pw, margin = spec["width"], spec["margin"]
    content_w = pw - 2 * margin
    end = 102.0 + count * spec["default_row_height"]
    return {
        "header_banner": {"x": 0.0, "top_y": 0.0, "w": pw, "h": 45.0},
        "store_title": {"x": margin, "top_y": 10.0, "w": content_w * 0.6, "h": 15.0},
        "doc_label": {"x": margin + content_w * 0.6, "top_y": 10.0, "w": content_w * 0.4, "h": 15.0},
        "meta_info": {"x": margin, "top_y": 50.0, "w": content_w, "h": 35.0},
        "table_header": {"x": margin, "top_y": 90.0, "w": content_w, "h": 10.0},
        "table_start_y": 102.0,
        "row_height": spec["default_row_height"],
        "table_end_y": end,
        "totals_box": {"x": pw - margin - 70.0, "top_y": end + 15.0, "w": 70.0, "h": 30.0},
    }


def _design_blocks(kind, spec, count):
    """Reserve a headline, one row per entry and a closing contact or action strip."""
    title, body, footer = {
        "business_card": ("name", "contact_details", "company"),
        "signage": ("headline", "directions", "location"),
        "flyer": ("headline", "offers", "call_to_action"),
        "poster": ("headline", "event_details", "venue"),
    }.get(kind, ("title", "content", "footer"))
    margin = spec["margin"]
    width = spec["width"] - 2 * margin
    row = spec["default_row_height"]
    title_height = max(row, (spec["height"] - 2 * margin) * 0.25)
    top = 1.5 * margin + title_height
    height = max(1, count) * row
    closing = {"x": margin, "top_y": top + height + margin / 2, "w": width, "h": row}
    return {
        title: {"x": margin, "top_y": margin, "w": width, "h": title_height},
        body: {"x": margin, "top_y": top, "w": width, "h": height},
        footer: closing,
        # Old consumers use totals_box to measure the final occupied extent.
        "totals_box": closing.copy(),
    }


def _fits_page(blocks, width, height):
    if "table_start_y" in blocks:
        if not 0 <= blocks["table_start_y"] <= blocks["table_end_y"] <= height or blocks["row_height"] <= 0:
            return False
    for box in blocks.values():
        if isinstance(box, dict):
            if not (0 <= box["x"] < box["x"] + box["w"] <= width
                    and 0 <= box["top_y"] < box["top_y"] + box["h"] <= height):
                return False
    return True


def plan_design_layout(
    doc_type: str = "invoice",
    paper_size: str = "A4",
    item_count: int = 3,
) -> ToolResult:
    """【Agent 阶段 1：架构师】计算文档网格、边距、各区块 Top-Left 坐标与比例建议。

    Args:
        doc_type: "invoice" | "business_card" | "signage" | "flyer" | "poster"
        paper_size: "A4" | "A5" | "signage_200x80" | "business_card"
        item_count: 表格或条目数量

    Returns:
        包含 Top-Left 坐标方案和排版推荐参数的 ToolResult
    """
    spec = get_paper_spec(paper_size)
    pw, ph = spec["width"], spec["height"]
    margin = spec["margin"]
    content_w = pw - (margin * 2)
    if not isinstance(item_count, int) or isinstance(item_count, bool) or item_count < 0:
        return ToolResult.fail("item_count must be a non-negative integer")

    kind = doc_type.strip().casefold()
    if item_count <= ph / spec["default_row_height"]:
        blocks = (_invoice_blocks(spec, item_count) if kind == "invoice"
                  else _design_blocks(kind, spec, item_count))
        if _fits_page(blocks, pw, ph):
            layout = {
                "page_width": pw, "page_height": ph, "margin": margin, "content_width": content_w,
                "blocks": blocks,
                "font_spec": {key: value for key, value in spec.items() if key.endswith("_pt")},
            }
            return ToolResult.ok(f"为 {paper_size} {doc_type} 生成 Top-Left 布局规划", layout=layout)
    return ToolResult.fail(f"{doc_type} layout exceeds {paper_size} page bounds ({pw} × {ph} mm)",
                           code="LAYOUT_OVERFLOW")


@_layout_tool
@_millimeter_drawing
def apply_visual_styling(
    palette_name: str = "corporate_navy",
    show_diagonal_banner: bool = True,
) -> ToolResult:
    """【Agent 阶段 2：视觉设计师】创建装饰性斜角 Header 造型、应用 CMYK 色彩调色板。

    Args:
        palette_name: "corporate_navy" | "slate_charcoal" | "emerald_green"
        show_diagonal_banner: 是否在顶部创建装饰斜角 Banner

    Returns:
        包含应用调色板及创建造型信息的 ToolResult
    """
    created = []
    if show_diagonal_banner:
        page = get_connection().app.ActiveDocument.ActivePage
        sid = _created_id(shapes.create_rectangle(0, 0, page.SizeWidth, 45.0))
        _fill_cmyk(sid, *get_palette(palette_name)["header_bg"])
        _require(colors.set_no_outline(sid))
        created.append("header_bg_banner")
    return ToolResult.ok(f"成功应用 {palette_name} 色彩与视觉样式",
                         palette_used=palette_name, created_elements=created)


# =============================================================================
# Agent 阶段 3: 质检员 Agent — 印前转曲、溢出检查与生产导出
# =============================================================================

@_layout_tool
def inspect_and_export_production(
    output_base_name: str = "output_doc",
    output_dir: str = "output",
    export_pdf_flag: bool = True,
    export_dxf_flag: bool = True,
    *,
    output_pdf_path: str = "",
    output_dxf_path: str = "",
    output_preview_path: str = "",
) -> ToolResult:
    """检查文字溢出，保留可编辑文字，导出印刷 PDF、激光 DXF 和视觉 PNG 预览图。

    Args:
        output_base_name: 文件名主名 (如 "INV-2041")
        output_dir: 输出根目录
        export_pdf_flag: 是否导出 PDF
        export_dxf_flag: 是否导出 DXF

    Returns:
        包含导出文件路径和质检报告的 ToolResult
    """
    overflow_res = preflight.check_text_overflow_all()
    report = _require(overflow_res)
    if report.get("passed") is False or report.get("overflow_count") or report.get("overflow_items"):
        return ToolResult.fail(overflow_res.message or "Text overflow", code="TEXT_OVERFLOW", details=report)
    # The legacy checker inspects only top-level objects on the active page.
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW 未连接")
    result = conn.safe_call(lambda: _check_frame_overflow(conn.app.ActiveDocument))
    if not result["success"]:
        return ToolResult.fail(result.get("error") or "Text overflow check failed", code="TEXT_OVERFLOW")

    out_dir = Path(output_dir)
    preview_path = output_preview_path or str(out_dir / "preview" / f"{output_base_name}.png")
    pdf_path = output_pdf_path or str(out_dir / "print" / f"{output_base_name}.pdf")
    dxf_path = output_dxf_path or str(out_dir / "laser" / f"{output_base_name}.dxf")
    preview = _require(export.export_preview_png(preview_path, width_px=500))
    pdf = _require(export.export_pdf(pdf_path, bleed=3.0, crop_marks=True)) if export_pdf_flag else None
    dxf = _require(export.export_dxf(dxf_path)) if export_dxf_flag else None
    return ToolResult.ok(
        f"质检与生产导出完成: {output_base_name}",
        pdf_path=pdf.get("path", pdf_path) if pdf is not None else None,
        dxf_path=dxf.get("path", dxf_path) if dxf is not None else None,
        preview_path=preview.get("path", preview_path),
        overflow_check=overflow_res.message,
    )

def list_design_skills() -> ToolResult:
    """【查询 Agent 设计 Skill 列表】返回系统中启用的所有 Agent 设计 Skill 和规范库。"""
    skills_dir = Path(__file__).resolve().parent.parent.parent / ".agents" / "skills"
    skills = []
    if skills_dir.exists():
        for sdir in skills_dir.iterdir():
            skill_md = sdir / "SKILL.md"
            if skill_md.is_file():
                skills.append({
                    "name": sdir.name,
                    "path": str(skill_md),
                })
    return ToolResult.ok(f"发现 {len(skills)} 个 Agent 设计 Skill", skills=skills)
