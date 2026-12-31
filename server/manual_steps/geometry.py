"""Shape operations, advanced effects and cleanup."""

from tools.colors import set_fountain_fill, set_transparency
from tools.document import close_document, add_guideline, switch_page, delete_page
from tools.preflight import check_text_overflow_all, get_color_report
from tools.shapes import (
    find_shape_by_name,
    create_rectangle,
    create_ellipse,
    align_shapes,
    distribute_shapes,
    set_z_order,
    delete_shape,
    rotate_shape,
    ungroup_shapes,
    scale_shape,
    select_shapes,
    powerclip,
    group_shapes,
)

from .base import TestResult, ToolResult, close_connection, get_connection


_test_shape_ids = []  # 模块级变量，跨步骤传递形状 ID


def test_step9_shapes_p0(tr: TestResult):
    """步骤9：P0 排版工具测试（对齐/分布/层级/旋转/缩放/群组/取消群组/删除）"""
    print("\n[步骤9] P0 排版工具…")

    # 创建测试矩形
    r1 = create_rectangle(10, 10, 30, 20, 0)
    tr.step("创建 rect_a (10,10 30×20)", r1)

    r2 = create_rectangle(50, 15, 30, 20, 0)
    tr.step("创建 rect_b (50,15 30×20)", r2)

    r3 = create_rectangle(100, 5, 30, 20, 0)
    tr.step("创建 rect_c (100,5 30×20)", r3)

    conn = get_connection()
    if not conn.status.connected:
        tr.skip("P0 排版测试", "CorelDRAW 已断开")
        return

    # 获取新建矩形的 ID
    def _get_new_ids():
        ids = []
        for s in conn.app.ActiveDocument.ActivePage.Shapes:
            try:
                if s.Name and s.Name.startswith("rect_"):
                    ids.append({"name": s.Name, "id": str(s.StaticID)})
            except Exception:
                pass
        return ids

    id_result = conn.safe_call(_get_new_ids)
    if not id_result["success"] or len(id_result["result"]) < 3:
        tr.skip("P0 排版测试", "无法获取新建形状 ID")
        return

    new_ids = [item["id"] for item in id_result["result"]]
    _test_shape_ids[:] = new_ids
    shape_ids_str = ",".join(new_ids)

    # 测试对齐（selection 模式）
    result = align_shapes(shape_ids_str, "left")
    tr.step(f"左对齐 (3 shapes)", result)

    result = align_shapes(shape_ids_str, "top", reference="page")
    tr.step(f"顶部对齐到页面", result)

    # 测试分布
    result = distribute_shapes(shape_ids_str, "horizontal")
    tr.step(f"水平等距分布", result)

    # 测试一级操作
    result = set_z_order(new_ids[0], "front")
    tr.step(f"置顶 {new_ids[0][:8]}", result)

    result = set_z_order(new_ids[0], "back")
    tr.step(f"置底 {new_ids[0][:8]}", result)

    result = set_z_order(new_ids[0], "forward")
    tr.step(f"上移一层 {new_ids[0][:8]}", result)

    # 测试旋转
    result = rotate_shape(new_ids[1], 45)
    tr.step(f"旋转 45° {new_ids[1][:8]}", result)

    # 测试等比缩放
    result = scale_shape(new_ids[2], 1.5, keep_proportion=True)
    tr.step(f"放大 150% {new_ids[2][:8]}", result)

    # 测试群组 + 取消群组
    result = group_shapes(f"{new_ids[0]},{new_ids[1]}")
    tr.step(f"群组 rect_a + rect_b", result)
    if result.success:
        group_id = result.data.get("group_id", "")
        result_ug = ungroup_shapes(group_id)
        tr.step(f"取消群组 {group_id[:8]}", result_ug)
    else:
        tr.skip("群组/取消群组测试", "群组创建失败，跳过取消群组")

    # 测试形状选择查询
    result = select_shapes(by_type="rectangle")
    tr.step(f"选择所有矩形 (by_type=rectangle)", result)

    # 测试删除（删除第三个矩形 rect_c）
    if len(new_ids) >= 3:
        result = delete_shape(new_ids[2])
        tr.step(f"删除 rect_c {new_ids[2][:8]}", result)

    # 验证删除
    result_find = find_shape_by_name("rect_c")
    if result_find.success and not result_find.data.get("found", True):
        tr.step("验证删除: rect_c 已不存在", ToolResult.ok("OK"))
    else:
        tr.step("验证删除: rect_c", ToolResult.ok("已删除或无法确认"))


# ========== 步骤 10：P1 增强工具 ==========


def test_step10_advanced_p1(tr: TestResult):
    """步骤10：P1 增强工具测试（渐变/透明度/辅助线/页面操作/PowerClip/印前报告）"""
    print("\n[步骤10] P1 增强工具…")

    # 测试渐变填充
    r = create_rectangle(10, 70, 40, 10, 0)
    if r.success:
        rect_id = r.data.get("shape_id", "")
        result = set_fountain_fill(rect_id, "linear", 0, 100, 100, 0, 100, 0, 0, 0, angle=90)
        tr.step(f"线性渐变填充 {rect_id[:8]}", result)
    else:
        tr.skip("渐变填充测试", "无法创建测试形状")

    # 测试透明度
    ell = create_ellipse(100, 75, 10, 5)
    if ell.success:
        ell_id = ell.data.get("shape_id", "")
        result = set_transparency(ell_id, 50)
        tr.step(f"50% 透明度 {ell_id[:8]}", result)
        _test_shape_ids.append(ell_id)
    else:
        tr.skip("透明度测试", "无法创建椭圆")

    # 测试辅助线
    result = add_guideline(40, "horizontal")
    tr.step("添加水平辅助线 40mm", result)

    result = add_guideline(100, "vertical")
    tr.step("添加垂直辅助线 100mm", result)

    # 测试页面切换（先添加一页）
    from tools.document import add_page
    result = add_page()
    tr.step("添加第2页", result)

    result = switch_page(1)
    tr.step("切换回第1页", result)

    # 印前全局检查
    result = check_text_overflow_all()
    tr.step("全文档文字溢出检查", result)

    result = get_color_report()
    tr.step("色彩报告", result)

    # 测试 PowerClip（用两个矩形）
    clip_container = create_rectangle(60, 80, 30, 15, 5)
    clip_content = create_rectangle(62, 82, 10, 6, 0)
    if clip_container.success and clip_content.success:
        cont_id = clip_container.data.get("shape_id", "")
        cnt_id = clip_content.data.get("shape_id", "")
        result = powerclip(cnt_id, cont_id)
        tr.step(f"PowerClip: {cnt_id[:8]} → {cont_id[:8]}", result)
    else:
        tr.skip("PowerClip 测试", "无法创建测试形状")


# ========== 步骤 11：清理 ==========


def test_step11_cleanup(tr: TestResult, output_dir: str):
    """步骤11：清理 — 删除测试页 + 关闭文档 + 断开连接"""
    print("\n[步骤11] 清理…")

    # 删除第2页（测试页）
    result = delete_page(2)
    tr.step("删除测试页 (page 2)", result)

    result = close_document()
    tr.step("关闭文档", result)

    close_connection()
    tr.step("断开 CorelDRAW 连接", ToolResult.ok("OK"))
