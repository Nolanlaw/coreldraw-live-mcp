"""Compatibility surface for native readback and patch verification."""
from copy import deepcopy
import math
import sys
import types
import unicodedata

import core.verify.delta as _delta
import core.verify.reopen as _reopen
import core.verify.targets as _targets
import core.verify.intent as _intent
import core.verify.flow as _flow
import core.verify.proofs as _proofs
import core.verify.resources as _resources
import core.verify.hierarchy as _hierarchy
import core.verify.preservation as _preservation
import core.verify.final as _final
import core.verify.pipeline as _pipeline

from core.advanced_fills import ADVANCED_FILL_OPS
from core.artistic_media import ARTISTIC_CREATE, verify_calligraphic
from core.artistic_media_edit import artistic_edit_permissions, artistic_fill_permissions
from core.bitmaps import BITMAP_OPERATION_NAMES, verify_monochrome_paint
from core.clone_verification import clone_patch_permissions
from core.clones import CLONE_OP_NAMES
from core.dimensions import (
    DIMENSION_DETACH, DIMENSION_OPS, verify_dimension_detach, verify_dimension_graph,
    verify_dimension_requested,
)
from core.effects import (
    CREATE_EFFECT_TYPES, EFFECT_LIFECYCLE, verify_baked_shape, verify_contour, verify_effect,
    verify_effect_edit, verify_lens_paint, verify_separated_shadow_part,
)
from core.geometry import _curve_box, _curve_matches, _requested_curve, _transform_curve, verify_created_arc
from core.layout_verification import verify_page_layout
from core.mesh_fills import (
    MESH_FILL_OPS, verify_mesh_grid_bounds, verify_mesh_intent, verify_mesh_transparency_patch,
)
from core.mesh_node_native import MESH_NODE_OP, verify_mesh_node_result
from core.mesh_placement import MESH_AFFINE_OPS, mesh_affine_parameters, verify_mesh_intrinsic_placement
from core.node_topology import CORNER_OP_NAMES, NODE_TOPOLOGY_OP_NAMES, corner_parameters
from core.repetition import verify_repetition
from core.special_fills import SPECIAL_FILL_OPS, verify_special_fill
from core.style_paint import color_matches, style_field, verify_gradient
from core.style_values import BLENDS
from core.symbol_verification import symbol_patch_permissions
from core.table_verification import table_patch_permissions
from core.text_flow import TEXT_FLOW_OP_NAMES
from core.text_path import TEXT_PATH_OP_NAMES, verify_text_path_patch
from core.verify.delta import differences
from core.verify.flow import _verify_flow_chain
from core.verify.intent import (
    _final_curve_readback, _verify_final_fill, _verify_final_intent,
    _verify_final_outline, _verify_final_transparency,
)
from core.verify.pipeline import check_patch
from core.verify.reopen import (
    canonical_dimension_parts, dimension_restoration_differences,
    empty_cjk_refill_character_unchanged, reopened_content,
)
from core.verify.targets import (
    _BITMAP_FRAME, _TRANSFORMS, _bind_targets, _creates_shape, _resolve_id,
    _restrict_permissions, _validate_patch_inputs, verify_created_code, verify_reflow_frame_paint,
)

_PARTS = (
    _delta, _reopen, _targets, _intent, _flow, _proofs, _resources,
    _hierarchy, _preservation, _final, _pipeline,
)


class _FacadeModule(types.ModuleType):
    """Propagate replacements to both definitions and imported references."""

    def __setattr__(self, name, value):
        if name in vars(self) and not name.startswith("__"):
            for part in _PARTS:
                if name in vars(part):
                    setattr(part, name, value)
        super().__setattr__(name, value)


sys.modules[__name__].__class__ = _FacadeModule
