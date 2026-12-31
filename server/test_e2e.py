"""Run the manual native diagnostic with python server/test_e2e.py."""

import os
import sys
import tempfile
import types
from pathlib import Path

__test__ = False

_server_dir = str(Path(__file__).resolve().parent)
if _server_dir not in sys.path:
    sys.path.insert(0, _server_dir)

from manual_steps import base, document, geometry
from manual_steps.base import TestResult, ToolResult, close_connection, get_connection, init_connection, test_step1_connection
from manual_steps.document import (
    assign_to_layer, check_dimensions, check_rgb_colors, check_text_overflow, convert_text_to_curves,
    create_document, create_layer, create_text_frame, export_dxf, export_jpeg, export_pdf, export_png,
    export_preview_png, get_layers, set_text_content, test_step2_create_document,
    test_step3_create_placeholders, test_step4_replace_text, test_step5_text_overflow,
    test_step6_preflight, test_step7_layers, test_step8_export,
)
from manual_steps.geometry import (
    _test_shape_ids, add_guideline, align_shapes, check_text_overflow_all, close_document,
    create_ellipse, create_rectangle, delete_page, delete_shape, distribute_shapes, find_shape_by_name,
    get_color_report, group_shapes, powerclip, rotate_shape, scale_shape, select_shapes,
    set_fountain_fill, set_transparency, set_z_order, switch_page, test_step9_shapes_p0,
    test_step10_advanced_p1, test_step11_cleanup, ungroup_shapes,
)


def main():
    tr = TestResult()

    output_dir = tempfile.mkdtemp(prefix="coreldraw_e2e_")

    print(f"CorelDRAW MCP — 端到端测试\n输出目录: {output_dir}")

    if not test_step1_connection(tr) or not test_step2_create_document(tr, output_dir):
        print(tr.summary())
        return 1

    test_step3_create_placeholders(tr)
    test_step4_replace_text(tr)
    test_step5_text_overflow(tr)
    test_step7_layers(tr)      # layer assign BEFORE convert_to_curves
    test_step6_preflight(tr)   # convert_to_curves after layer assign
    test_step8_export(tr, output_dir)

    test_step9_shapes_p0(tr)
    test_step10_advanced_p1(tr)
    test_step11_cleanup(tr, output_dir)
    print(tr.summary())

    if tr.failed > 0:
        print(f"\n⚠️  输出文件保留在: {output_dir}")
    else:
        print(f"\n✅ 所有测试通过！输出文件: {output_dir}")

    return 0 if tr.failed == 0 else 1


_parts = (base, document, geometry,)
_owners = {
    name: tuple(part for part in _parts if name in vars(part))
    for name in tuple(globals()) if not name.startswith("__")
}


class _FacadeModule(types.ModuleType):
    """Forward compatibility patches to each module that uses the binding."""

    def __setattr__(self, name, value):
        for part in _owners.get(name, ()):
            setattr(part, name, value)
        super().__setattr__(name, value)

    def __delattr__(self, name):
        for part in _owners.get(name, ()):
            if name in vars(part):
                delattr(part, name)
        super().__delattr__(name)


sys.modules[__name__].__class__ = _FacadeModule


if __name__ == "__main__":
    sys.exit(main())
