"""Document creation, placeholders, preflight, layers and exports."""

import os

from tools.document import create_document
from tools.export import export_pdf, export_dxf, export_preview_png, export_png, export_jpeg
from tools.layers import create_layer, assign_to_layer, get_layers
from tools.preflight import check_dimensions, check_rgb_colors
from tools.text import create_text_frame, set_text_content, check_text_overflow, convert_text_to_curves

from .base import TestResult, ToolResult, get_connection


def test_step2_create_document(tr: TestResult, output_dir: str):
    """步骤2：创建测试文档"""
    print("\n[步骤2] 创建测试文档 (200×80mm)…")
    result = create_document(200, 80, "mm")
    tr.step("创建文档 200×80mm", result)
    return result.success


def test_step3_create_placeholders(tr: TestResult):
    """步骤3：创建占位符文字"""
    print("\n[步骤3] 创建占位符文字…")

    result1 = create_text_frame(20, 25, 160, 30, "房间号")
    tr.step("创建 placeholder_room (x:20 y:25 w:160 h:30)", result1)

    result2 = create_text_frame(20, 45, 160, 20, "部门名称")
    tr.step("创建 placeholder_dept (x:20 y:45 w:160 h:20)", result2)


def test_step4_replace_text(tr: TestResult):
    """步骤4：替换文字内容"""
    print("\n[步骤4] 替换文字内容…")
    conn = get_connection()

    def _rename_shapes():
        doc = conn.app.ActiveDocument
        text_shapes = []
        for s in doc.ActivePage.Shapes:
            try:
                _ = s.Text
                text_shapes.append(s)
            except Exception:
                continue
        renamed = []
        if len(text_shapes) >= 1:
            text_shapes[0].Name = "placeholder_room"
            renamed.append("placeholder_room")
        if len(text_shapes) >= 2:
            text_shapes[1].Name = "placeholder_dept"
            renamed.append("placeholder_dept")
        return renamed

    result = conn.safe_call(_rename_shapes)
    if not result["success"]:
        tr.step("重命名形状", ToolResult.fail(result.get("error", "失败")))
        return
    renamed = result["result"]
    if "placeholder_room" not in renamed:
        tr.skip("重命名形状", "文字形状不足")
        return
    tr.step("重命名形状 → placeholder_room", ToolResult.ok("OK"))
    if "placeholder_dept" in renamed:
        tr.step("重命名形状 → placeholder_dept", ToolResult.ok("OK"))

    result1 = set_text_content("placeholder_room", "301")
    tr.step("替换 placeholder_room → '301'", result1)

    result2 = set_text_content("placeholder_dept", "研发中心")
    tr.step("替换 placeholder_dept → '研发中心'", result2)


def test_step5_text_overflow(tr: TestResult):
    """步骤5：文字溢出检查"""
    print("\n[步骤5] 文字溢出检查…")

    result1 = check_text_overflow("placeholder_room")
    tr.step("placeholder_room 溢出检查", result1)

    result2 = check_text_overflow("placeholder_dept")
    tr.step("placeholder_dept 溢出检查", result2)


def test_step6_preflight(tr: TestResult):
    """步骤6：印前检查"""
    print("\n[步骤6] 印前检查…")

    result1 = check_dimensions(200, 80, 0.5)
    tr.step("尺寸检查 (200×80 ±0.5mm)", result1)

    result2 = check_rgb_colors()
    tr.step("RGB 颜色检查", result2)

    result3 = convert_text_to_curves("placeholder_room")
    tr.step("placeholder_room 转曲", result3)

    result4 = convert_text_to_curves("placeholder_dept")
    tr.step("placeholder_dept 转曲", result4)


def test_step7_layers(tr: TestResult):
    """步骤7：图层管理"""
    print("\n[步骤7] 图层管理…")

    result1 = create_layer("laser_red")
    tr.step("创建图层 laser_red", result1)

    result2 = create_layer("laser_white")
    tr.step("创建图层 laser_white", result2)

    result3 = get_layers()
    tr.step(f"获取图层列表", result3)

    result4 = assign_to_layer("placeholder_room", "laser_white")
    tr.step(f"placeholder_room → laser_white", result4)


def test_step8_export(tr: TestResult, output_dir: str):
    """步骤8：导出文件（PDF/DXF/PNG/JPEG/PDF-X）"""
    print("\n[步骤8] 导出文件…")

    preview_path = os.path.join(output_dir, "test_preview.png")
    pdf_path = os.path.join(output_dir, "test_output.pdf")
    dxf_path = os.path.join(output_dir, "test_output.dxf")
    png_path = os.path.join(output_dir, "test_output.png")
    jpg_path = os.path.join(output_dir, "test_output.jpg")
    pdfx_path = os.path.join(output_dir, "test_output_pdfx.pdf")

    result1 = export_preview_png(preview_path, 400)
    tr.step(f"导出预览 PNG: {preview_path}", result1)

    result2 = export_pdf(pdf_path, color_profile="ISO_Coated_v2", bleed=3, crop_marks=True)
    tr.step(f"导出印刷 PDF: {pdf_path}", result2)

    result3 = export_dxf(dxf_path, version="R14")
    tr.step(f"导出激光 DXF: {dxf_path}", result3)

    result4 = export_png(png_path, dpi=300)
    tr.step(f"导出高清 PNG: {png_path}", result4)

    # 新增：JPEG 导出
    result5 = export_jpeg(jpg_path, quality=85, dpi=150)
    tr.step(f"导出 JPEG: {jpg_path}", result5)

    # 新增：PDF/X 导出
    result6 = export_pdf(pdfx_path, color_profile="ISO_Coated_v2", bleed=3, crop_marks=True, pdfx_version="PDFX4")
    tr.step(f"导出 PDF/X-4: {pdfx_path}", result6)

    # 检查文件是否存在
    checks = [
        (preview_path, "预览PNG"), (pdf_path, "PDF"), (dxf_path, "DXF"),
        (png_path, "高清PNG"), (jpg_path, "JPEG"), (pdfx_path, "PDF/X-4"),
    ]
    for fpath, label in checks:
        if os.path.isfile(fpath):
            size = os.path.getsize(fpath)
            tr.step(f"文件验证: {label} ({size:,} bytes)", ToolResult.ok("OK"))
        else:
            tr.step(f"文件验证: {label}", ToolResult.fail("文件不存在"))

    # PNG 视觉验证
    try:
        from PIL import Image

        for fpath, label in [(preview_path, "预览PNG"), (png_path, "高清PNG")]:
            if not os.path.isfile(fpath):
                continue
            with Image.open(fpath).convert("RGB") as image:
                nonwhite = sum(1 for pixel in image.getdata() if pixel != (255, 255, 255))
            if nonwhite > 100:
                tr.step(f"视觉验证: {label} 非白像素 {nonwhite:,}", ToolResult.ok("OK"))
            else:
                tr.step(f"视觉验证: {label}", ToolResult.fail("导出图像疑似空白"))
    except Exception as e:
        tr.step("视觉验证: PNG", ToolResult.fail(str(e)))
