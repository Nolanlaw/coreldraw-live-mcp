# Modified for the CorelDRAW 2019 local fork; see CHANGELOG.md.
"""Compile and validate the complete ordered request before starting a group."""
from __future__ import annotations

import threading
from core.constants import SOURCE
from core.batch_compiler import CompiledBatch, compile_batch, creates_shape
from core.dimensions import DIMENSION_OPS
from core.fonts import glyph_coverage, font_plan, validate_native_text
from core.named_styles import NAMED_STYLE_OPS
from core.pages import PAGE_OP_NAMES
from core.native_identity import _same_native
from core.ops.index import ShapeIndex
from core.ops.context import _target_id, _Prepared, Preflight
from core.ops.references import _INPUT_CHECK_OPS, check_references, check_inputs, reserve_result
from core.ops.guards import (
    _CREATION_OPS, _LAYER_OPS, _GEOMETRY_OPS, _STRUCTURE_OPS, _IMPORT_BOOL_OPS, _SIMPLE_NATIVE_OPS,
    check_creation, check_simple_native, check_target, check_layers, check_geometry, check_structure,
    check_import_and_boolean,
)


_PLAN_OPS = frozenset({"bitmap.crop", "layer.set_master", "text.set_paragraph"}).union(PAGE_OP_NAMES, NAMED_STYLE_OPS)
_TEXT_VALUE_OPS = frozenset({
    "text.create_frame", "text.create_artistic", "text.set_content", "table.set_cell_text", "table.create",
}).union(DIMENSION_OPS)
_FONT_OPS = frozenset({"text.create_frame", "text.create_artistic", "text.set_style", "text.set_content"})


def _check_plans(state: Preflight, op):
    style_plan, master_plan, paragraph_plan, page_plan = state.plans
    normalized, name = state.normalized, op['op']
    if name == "bitmap.crop" and op["destructive"]:
        raise ValueError("Destructive crop needs the pixel-grid preservation verifier")
    if name in PAGE_OP_NAMES:
        if len(normalized)!=1 or page_plan is None or page_plan.get('operation')!=op:
            raise ValueError('A page lifecycle operation requires its own complete document preflight')
    if name=='layer.set_master':
        if len(normalized)!=1:raise ValueError('Convert layer ownership in its own batch')
        if master_plan is None or master_plan.get('operation')!=op:
            raise ValueError('A complete layer ownership preflight is required')
    if name=='text.set_paragraph':
        if len(normalized)!=1:raise ValueError('Change paragraph formatting in its own batch')
        if paragraph_plan is None or paragraph_plan.get('operation')!=op:
            raise ValueError('A complete paragraph formatting preflight is required')
    if name in NAMED_STYLE_OPS:
        if len(normalized)!=1:raise ValueError('Change a document style in its own batch')
        if style_plan is None or style_plan.get('operation')!=op:
            raise ValueError('A complete document style preflight is required before this transaction')


def _check_text_values(op):
    name = op['op']
    if name in {'text.create_frame','text.create_artistic','table.set_cell_text'}:
        validate_native_text(op['text'],SOURCE.get('major'))
    elif name == "table.create":
        for row in op.get("initial_texts", ()):
            for cell in row:
                validate_native_text(cell, SOURCE.get("major"))
    elif name=='text.set_content':
        validate_native_text(op['value'],SOURCE.get('major'))
    elif name.startswith('dimension.'):
        for key in ('prefix','suffix'):
            if key in op:validate_native_text(op[key],SOURCE.get('major'))


def _check_fonts(state, op, shape, target):
    name, normalized, virtual = op['op'], state.normalized, state.virtual
    if name in {"text.create_frame", "text.create_artistic"}:
        font_plan(op["font_family"], op["text"], op.get("fallback_font_family"))
        if op.get('paragraph_effects'):
            if len(normalized)!=1:raise ValueError('Create a paragraph-effect frame in its own batch')
            from core.paragraph_effects import preflight_effect_creation
            preflight_effect_creation(op['text'],op['paragraph_effects'])
    elif name == "text.set_style" and op.get("font_family") and target not in virtual:
        content=str(shape.Text.Story.Text)
        if 'start'in op:content=content[op['start']:op['start']+op['count']]
        font_plan(op["font_family"], content, op.get("fallback_font_family"))
    elif name == "text.set_content" and target not in virtual:
        glyph_coverage(str(shape.Text.Story.Font), op["value"])


def _same_placement_target(previous, instruction):
    # The typed coordinates vary, but adjacent absolute placements with the
    # same selectors have identical read-only native preconditions. Dispatch
    # still verifies live membership and editability for every single write.
    return (previous is not None and instruction.op in {"shape.move", "shape.resize", "shape.set_bounds"}
            and instruction.op == previous.op and instruction.references == previous.references)


def _prepare_step(state, instruction, previous):
    op = instruction.payload
    name = op["op"]
    if instruction.creates_name or state.deleted_ids or state.deleted_aliases:
        check_references(state, instruction)
    simple = name in _SIMPLE_NATIVE_OPS
    if not simple:
        if name in _PLAN_OPS:
            _check_plans(state, op)
        if name in _TEXT_VALUE_OPS:
            _check_text_values(op)
    target = instruction.target_ref.value if instruction.target_ref else ""
    shape = state.index.resolve_op_target(op, state.virtual) if target else None
    native_type = state.virtual_types.get(target)
    if target in state.virtual or (not simple and name in _INPUT_CHECK_OPS):
        check_inputs(state, op, target, native_type)
    if simple:
        if shape is not None and not _same_placement_target(previous, instruction):
            check_simple_native(state.index, name, shape, target)
        return op
    if name in _CREATION_OPS:
        check_creation(state, op, shape)
    if target:
        op, native_type = check_target(state, op, shape, target, native_type)
    if instruction.creates_name or creates_shape(name):
        reserve_result(state, op, native_type)
    if name in _LAYER_OPS:
        check_layers(state, op)
    if name in _GEOMETRY_OPS:
        check_geometry(state, op, shape, target)
    if name in _STRUCTURE_OPS:
        check_structure(state, op, shape, target)
    if name in _IMPORT_BOOL_OPS:
        check_import_and_boolean(state, op)
    if name in _FONT_OPS:
        _check_fonts(state, op, shape, target)
    if name in {"append_page", "page.append", "page.add", "add_page"} and len(state.normalized) > 1:
        raise ValueError("Append a page in its own batch, then bind it explicitly")
    return op


def prepare_operations(doc, operations, *, index=None, compiled: CompiledBatch | None = None,
                       style_plan=None, master_plan=None, paragraph_plan=None, page_plan=None):
    if index is not None:
        index._prepared = None
    if compiled is None:
        batch = compile_batch(operations)
    else:
        compiled.check_integrity()
        batch = compiled
    if "table" in batch.op_families and len(batch.operations) != 1:
        raise ValueError("Change a table in its own batch")
    page = doc.ActivePage
    if index is None:
        index = ShapeIndex(page)
        index.validate_unique_ids()
    else:
        if not _same_native(index._page, page):
            raise ValueError("Prepared index belongs to a different page")
        index.validate_bindings()
    index.bind_names(batch.read_set)
    normalized = list(batch.operations)
    plans = (style_plan, master_plan, paragraph_plan, page_plan)
    state = Preflight(doc, index, normalized, plans)
    previous = None
    for instruction in batch.compiled_ops:
        normalized[instruction.index] = _prepare_step(state, instruction, previous)
        previous = instruction
    if compiled is not None:
        index._prepared = _Prepared(doc, index._page, threading.get_ident(), batch, operations, plans, tuple(normalized))
    return normalized


def font_reports(doc, operations, *, index=None):
    reports = []
    index = ShapeIndex(doc.ActivePage) if index is None else index
    for number, op in enumerate(operations):
        if op["op"] in {"text.create_frame", "text.create_artistic"}:
            reports.append({"operation": number, **font_plan(op["font_family"], op["text"], op.get("fallback_font_family"))})
        elif op["op"] == "text.set_style" and op.get("font_family"):
            target = _target_id(op)
            if target in index.by_id or target in index.by_name:
                content=str(index.resolve_op_target(op).Text.Story.Text)
                if 'start'in op:content=content[op['start']:op['start']+op['count']]
                reports.append({"operation": number, **font_plan(op["font_family"], content, op.get("fallback_font_family"))})
        elif op["op"] == "text.set_content":
            target = _target_id(op)
            if target in index.by_id or target in index.by_name:
                story = index.resolve_op_target(op).Text.Story
                family = str(story.Font or "")
                if family:
                    reports.append({"operation": number, **glyph_coverage(family, op["value"])})
                else:
                    reports.append({"operation": number, "coverage_status": "mixed_native_font_ranges",
                                    "requires_native_preview": True,
                                    "warning": "Mixed native font ranges are preserved by minimal character edits; review the native preview for changed text."})
    return reports
