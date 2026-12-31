# Modified for the CorelDRAW 2019 local fork; see CHANGELOG.md.
"""智能排版与多 Agent 协作工具 — 包含 Top-Left 坐标自动转换、美学设计系统与通用图像重建

解决传统生成中元素颠倒 (Upside-down)、文字重叠、字号失调等问题，
提供 3 个多 Agent 阶段工具与 2 个 master 宏工具 (create_smart_invoice, recreate_design_from_image)。
"""

import sys
import types
from tools import layout_context, layout_workflow, layout_invoice, layout_templates, layout_rebuild

from functools import wraps
import re
from pathlib import Path
from typing import Dict, Any, List, Optional
from core.appearance import read_text_overflow
from core.connection import get_connection
from core.constants import cdr
from core.models import ToolResult
from core.design_system import get_palette, get_paper_spec
from tools import colors, document, export, preflight, shapes, text
from tools.layout_context import (
    _TEMPLATES_DIR, _layout_tool, _require, _created_id, _fill_cmyk, _millimeter_drawing, _text_shapes,
    _check_frame_overflow,
)
from tools.layout_workflow import (
    plan_design_layout, apply_visual_styling, inspect_and_export_production, list_design_skills,
)
from tools.layout_invoice import create_smart_invoice
from tools.layout_templates import create_banner_design, create_business_card, create_flyer_design
from tools.layout_rebuild import recreate_design_from_image, reedit_active_document, create_structured_table

_CHILDREN = (
    layout_context, layout_workflow, layout_invoice, layout_templates, layout_rebuild,
)


class _FacadeModule(types.ModuleType):
    """Keep the historical patch points shared by all implementation modules."""

    def __setattr__(self, name, value):
        if not name.startswith("__"):
            for child in _CHILDREN:
                if name in vars(child):
                    setattr(child, name, value)
        super().__setattr__(name, value)


sys.modules[__name__].__class__ = _FacadeModule
