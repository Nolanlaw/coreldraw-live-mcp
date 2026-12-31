"""Linked text frame operations and UTF-16 preservation checks."""
from __future__ import annotations

import sys
import types

import core.flow_interval as _flow_interval
import core.flow_runs as _flow_runs
import core.flow_frames as _flow_frames
import core.flow_preflight as _flow_preflight
import core.flow_proofs as _flow_proofs
import core.flow_mutation as _flow_mutation

from typing import Any, Literal
from pydantic import Field
from core.contract_base import Target
from core.style_values import read_text_overflow
from core.flow_interval import _get_shape_id, detached_interval_utf16
from core.flow_runs import (
    _utf16_slice, _same_format, slice_runs, _contiguous_extent, _paired_intervals, _irregular_intervals,
    _interval_row, _canonical_control, rich_text_difference, same_rich_text,
)
from core.flow_frames import (
    LinkFrames, UnlinkFrame, _normalize_op, _get_chain_shape_ids, read_frame_properties,
    read_text_flow_state, TEXT_FLOW_OPERATIONS, TEXT_FLOW_OP_NAMES,
)
from core.flow_preflight import preflight_link_frames, preflight_unlink_frame
from core.flow_proofs import verify_link_frames, verify_unlink_frame
from core.flow_mutation import apply_link_frames, _trim_independent_frame_copy, apply_unlink_frame

_PARTS = (
    _flow_interval, _flow_runs, _flow_frames, _flow_preflight, _flow_proofs,
    _flow_mutation,
)


class _FacadeModule(types.ModuleType):
    """Keep replacements of historical module attributes visible to their consumers."""

    def __setattr__(self, name, value):
        super().__setattr__(name, value)
        if not name.startswith("__"):
            for part in _PARTS:
                if name in vars(part):
                    setattr(part, name, value)


sys.modules[__name__].__class__ = _FacadeModule
