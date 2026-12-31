# Modified for the CorelDRAW 2019 local fork; see CHANGELOG.md.
"""Compatibility facade for native operations adapted from CubicDev1/corel-mcp (Apache-2.0).

The public entry points and historical helper bindings stay here. Preparation,
execution and readback live in core.ops and do not depend on this module.
"""
from __future__ import annotations

import hashlib
import json
import sys
import threading
import types
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from core.advanced_fills import (
    ADVANCED_FILL_OPS, apply_fill, bind_transparency_resource, generated_transparency_name,
    preflight_fill, read_fill_details, read_pattern_resources, read_transparency_resources,
)
from core.appearance import (
    BLENDS, apply_gradient, apply_outline, apply_text_style, read_native_styles, read_text_overflow,
    read_text_runs,
)
from core.artistic_media import ARTISTIC_CREATE, create_calligraphic, read_artistic_resources
from core.artistic_media_edit import ARTISTIC_EDIT, edit_calligraphic, preflight_calligraphic
from core.batch_compiler import CompiledBatch, compile_batch, creates_shape
from core.bitmaps import (
    BITMAP_OPERATION_NAMES, MODE_NAME_TO_ENUM, apply_convert_mode, apply_crop_bitmap,
    apply_rasterize_vector, apply_resample_bitmap, inspect_bitmap, preflight_bitmap,
    verify_bitmap_mutation, verify_monochrome_paint,
)
from core.clones import CLONE_OP_NAMES, apply_clone, preflight_clone, read_clone_state
from core.codes import code_geometry
from core.color_context import read_color_context
from core.constants import SOURCE, cdr, shape_type
from core.coordinates import Bounds, PageGeometry
from core.dimensions import (
    DIMENSION_OPS, apply_dimension, preflight_dimension, read_dimension, verify_dimension_number,
)
from core.effects import (
    CREATE_EFFECT_TYPES, EFFECT_LIFECYCLE, ENVELOPES, EXTRUDES, FEATHER_EDGES, FEATHER_TYPES,
    LENSES, SHADING, SHADOW_TYPES, edit_effect, read_effects, selected_effect, verify_contour,
    verify_effect, verify_effect_edit, verify_lens_paint,
)
from core.fonts import apply_font_plan, font_plan, glyph_coverage, preserve_text_format, validate_native_text
from core.geometry import apply_node_edit, ellipse_parameters, resolve_node
from core.layout import (
    LAYOUT_OP_NAMES, apply_layout, layer_collection, preflight_layout, resolve_layer, unique_layer_name,
)
from core.master_conversion import apply_master_conversion
from core.mesh_fills import MESH_FILL_OPS, apply_mesh, preflight_mesh
from core.mesh_node_native import MESH_NODE_OP, apply_mesh_node_plan
from core.mesh_placement import MESH_AFFINE_OPS, read_mesh_placement, verify_mesh_affine
from core.mesh_readback import read_mesh_resources
from core.named_styles import NAMED_STYLE_OPS, apply_named_style
from core.node_topology import (
    CORNER_OP_NAMES, NODE_TOPOLOGY_OP_NAMES, apply_node_topology, corner_parameters, preflight_node_topology,
)
from core.pages import PAGE_OP_NAMES, apply_page_change
from core.paragraph_formatting import apply_paragraph_change
from core.repetition import apply_repetition, preflight_repetition
from core.selection import selection_scope
from core.symbol_readback import read_symbol_content
from core.symbols import SYMBOL_OP_NAMES, apply_symbol, preflight_symbol
from core.tables import TABLE_OP_NAMES, apply_table, preflight_table, read_table, read_table_graph
from core.text_edits import _get_text_content, _set_text_bold, _set_text_content, _set_text_font, _set_text_size
from core.text_flow import (
    TEXT_FLOW_OP_NAMES, apply_link_frames, apply_unlink_frame, preflight_link_frames,
    preflight_unlink_frame, read_text_flow_state,
)
from core.text_path import (
    TEXT_PATH_OP_NAMES, apply_detach_from_path, apply_fit_to_path, apply_path_options,
    preflight_detach_from_path, preflight_fit_to_path, preflight_path_options, read_text_path_state,
)

from core.ops import (
    context, create, curve_native, curves, edit, effects, execute, guards, index, prepare,
    raster, receipts, references, snapshot, snapshot_fields, structure,
)
from core.ops.context import (
    BITMAP_FILTERS, NEW_EFFECTS, PORTS, TRACE_TYPES, _Prepared, _bitmap_source, _clone_native_proof,
    _layer, _position, _target_id,
)
from core.ops.create import _create_code
from core.ops.curves import (
    _curve_elements_readback, _curve_readback, _curve_readback_reference, _curve_signature, _native_curve,
)
from core.ops.execute import apply_operations_raw
from core.ops.index import ShapeIndex, _color, _rounded, _safe_attr, _walk_shapes
from core.ops.prepare import font_reports, prepare_operations
from core.ops.snapshot import (
    _DIRECT_READ, _SHAPE_QUERY, _batched_shape, _walk_snapshot_shapes, inspect_document_raw,
)
from core.ops.snapshot_fields import (
    _COLOR_FIELDS, _TEXT_PAINT_QUERY, _bitmap_state, _clone_state, _color_query, _primitive_geometry,
    _shape_type_name, _symbol_state, _text_flow, _text_paint, _with_bottom_left_reference,
)

_CHILDREN = (
    context, create, curve_native, curves, edit, effects, execute, guards, index, prepare,
    raster, receipts, references, snapshot, snapshot_fields, structure,
)


class _FacadeModule(types.ModuleType):
    """Forward patches and restores only to aliases of the same binding."""

    def __setattr__(self, name, value):
        if not name.startswith("__") and name in vars(self):
            previous = vars(self)[name]
            for child in _CHILDREN:
                if name in vars(child) and vars(child)[name] is previous:
                    setattr(child, name, value)
        super().__setattr__(name, value)


sys.modules[__name__].__class__ = _FacadeModule
