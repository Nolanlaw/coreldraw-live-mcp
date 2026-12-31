# Modified for the CorelDRAW 2019 local fork; see CHANGELOG.md.
"""Consume a prepared proof and dispatch exactly one handler per step."""
from __future__ import annotations

import threading
from core.batch_compiler import CompiledBatch, compile_batch
from core.coordinates import PageGeometry
from core.pages import PAGE_OP_NAMES
from core.native_identity import _same_native
from core.ops.index import ShapeIndex
from core.ops.context import Execution, Step
from core.ops.prepare import prepare_operations
from core.ops.receipts import begin_mesh_step, finish_step, finish_batch
from core.ops import create, edit, raster, effects, structure


# In the same order as the discriminated union. Aliases share a handler.
HANDLERS = {
    "shape.create_rectangle": create.primitive,
    "shape.create_ellipse": create.primitive,
    "text.create_frame": create.text_shape,
    "text.create_artistic": create.text_shape,
    "text.set_content": edit.text_content,
    "text.set_style": edit.text_style,
    "shape.set_bounds": create.place,
    "shape.move": create.place,
    "shape.resize": create.place,
    "fill.set_rgb": structure.solid_fill,
    "fill.set_cmyk": structure.solid_fill,
    "fill.remove": structure.no_fill,
    "outline.set": structure.outline,
    "shape.rotate": structure.rotate,
    "shape.delete": structure.delete,
    "shape.create_curve": create.curve,
    "curve.set_paths": raster.set_paths,
    "layer.create": structure.create_layer,
    "shape.move_to_layer": structure.move_to_layer,
    "bitmap.import": raster.import_bitmap,
    "bitmap.trace": raster.trace,
    "shape.boolean": raster.boolean,
    "shape.group": structure.group,
    "connector.create": structure.connector,
    "connector.set_ports": structure.ports,
    "append_page": structure.append_page,
    "page.append": structure.append_page,
    "page.add": structure.append_page,
    "add_page": structure.append_page,
    "page.duplicate": edit.page_change,
    "page.delete": edit.page_change,
    "page.move": edit.page_change,
    "page.reorder": edit.page_change,
    "fill.set_gradient": structure.gradient,
    "transparency.set_uniform": structure.transparency,
    "transparency.remove": structure.transparency,
    "shape.duplicate": structure.duplicate,
    "shape.flip": structure.flip,
    "shape.skew": structure.skew,
    "shape.order": structure.order,
    "layer.set_flags": structure.layer_flags,
    "shape.create_polygon": create.polygon,
    "shape.create_spiral": create.spiral,
    "powerclip.add": structure.clip,
    "powerclip.extract": structure.extract,
    "shape.ungroup": structure.ungroup,
    "shape.align": structure.align,
    "shape.create_arc": create.arc,
    "shape.create_pie": create.arc,
    "curve.node_move": raster.node_edit,
    "curve.node_set_type": raster.node_edit,
    "effect.create_contour": effects.contour,
    "effect.create_blend": effects.create_effect,
    "effect.create_lens": effects.create_effect,
    "effect.create_envelope": effects.create_effect,
    "effect.create_extrude": effects.create_effect,
    "effect.create_shadow": effects.create_effect,
    "effect.create_push_pull": effects.create_effect,
    "effect.create_zipper": effects.create_effect,
    "effect.create_twister": effects.create_effect,
    "effect.create_perspective": effects.create_effect,
    "effect.set_shadow": effects.lifecycle,
    "effect.set_push_pull": effects.lifecycle,
    "effect.set_zipper": effects.lifecycle,
    "effect.set_twister": effects.lifecycle,
    "effect.set_perspective": effects.lifecycle,
    "effect.set_contour": effects.lifecycle,
    "effect.set_blend_steps": effects.lifecycle,
    "effect.set_extrude_depth": effects.lifecycle,
    "effect.set_envelope_mode": effects.lifecycle,
    "effect.set_lens_amount": effects.lifecycle,
    "effect.remove": effects.lifecycle,
    "effect.separate": effects.lifecycle,
    "effect.bake": effects.lifecycle,
    "curve.node_delete": raster.node_topology,
    "curve.segment_add_node": raster.node_topology,
    "curve.node_break": raster.node_topology,
    "curve.nodes_join": raster.node_topology,
    "curve.subpath_reverse": raster.node_topology,
    "curve.subpath_set_closed": raster.node_topology,
    "curve.node_fillet": raster.node_topology,
    "curve.node_chamfer": raster.node_topology,
    "bitmap.rasterize_vector": raster.bitmap,
    "bitmap.resample": raster.bitmap,
    "bitmap.convert_mode": raster.bitmap,
    "bitmap.crop": raster.bitmap,
    "fill.set_pattern": raster.advanced_fill,
    "fill.copy": raster.advanced_fill,
    "fill.set_spot": raster.advanced_fill,
    "fill.create_mesh": raster.mesh_fill,
    "fill.set_mesh_grid": raster.mesh_fill,
    "fill.set_mesh_transparency": raster.mesh_fill,
    "fill.set_mesh_nodes": raster.mesh_nodes,
    "artistic_media.create_calligraphic": edit.create_stroke,
    "artistic_media.set_calligraphic": edit.edit_stroke,
    "fill.set_hatch": raster.advanced_fill,
    "fill.set_texture": raster.advanced_fill,
    "fill.set_postscript": raster.advanced_fill,
    "text.link_frames": edit.text_flow,
    "text.unlink_frame": edit.text_flow,
    "shape.create_code": create.code,
    "dimension.create_linear": create.dimension,
    "dimension.create_angular": create.dimension,
    "dimension.set_options": create.dimension,
    "dimension.detach": create.dimension,
    "text.fit_to_path": edit.text_path,
    "text.path_options": edit.text_path,
    "text.detach_from_path": edit.text_path,
    "shape.create_clone": edit.clone,
    "clone.set_links": edit.clone,
    "clone.restore_links": edit.clone,
    "symbol.define": edit.symbol,
    "symbol.create_instance": edit.symbol,
    "symbol.detach": edit.symbol,
    "shape.step_repeat": structure.repeat,
    "table.create": edit.table,
    "table.set_cell_text": edit.table,
    "table.insert_row": edit.table,
    "table.delete_row": edit.table,
    "table.set_row_height": edit.table,
    "layer.rename": structure.layout,
    "layer.delete": structure.layout,
    "layer.order": structure.layout,
    "document.set_background": structure.layout,
    "layer.set_master": edit.master_conversion,
    "text.set_paragraph": edit.paragraph,
    "style.create_from_shape": edit.named_style,
    "style.apply": edit.named_style,
    "style.set_fill_rgb": edit.named_style,
    "style.rename": edit.named_style,
    "style.delete": edit.named_style,
    "color_style.create": edit.named_style,
    "color_style.apply": edit.named_style,
    "color_style.set_rgb": edit.named_style,
    "color_style.rename": edit.named_style,
    "color_style.delete": edit.named_style,
    "table.insert_column": edit.table,
    "table.delete_column": edit.table,
    "table.set_column_width": edit.table,
    "table.merge_cells": edit.table,
    "table.unmerge_cells": edit.table,
    "table.split_cell": edit.table,
    "table.set_cell_margins": edit.table,
    "table.set_cell_fill": edit.table,
    "table.set_cell_alignment": edit.table,
    "table.distribute_rows": edit.table,
    "table.distribute_columns": edit.table,
}


def _consume(doc, operations, index, compiled, plans):
    proof = getattr(index, "_prepared", None)
    if proof is not None:
        index._prepared = None  # consume once, including on failure
    if (proof is None or proof.batch is not compiled or proof.doc is not doc
            or proof.thread != threading.get_ident()
            or (operations is not proof.inputs and operations is not compiled.operations
                and tuple(operations) != proof.operations)
            or any(a is not b for a, b in zip(proof.plans, plans))):
        raise ValueError("Prepared batch requires the same native preflight, page, index and plans")
    page = doc.ActivePage
    if not _same_native(proof.page, page):
        raise ValueError("Active page changed since preflight")
    compiled.check_integrity()
    return proof.operations


def _dispatch(run, instruction, op, number):
    shape = run.checked_target(instruction, op)
    name = op["op"]
    handler = HANDLERS.get(name)
    if handler is None:
        raise ValueError(f"Operation has no native implementation: {name}")
    step = Step(run, op, shape, {"index": number, "op": name})
    mesh_state = begin_mesh_step(step)
    if mesh_state is not None:
        step.recheck()
    step.shape = handler(step)
    item = finish_step(step, mesh_state)
    if instruction.creates_name and "shape_id" in item:
        run.index.bound_names[instruction.creates_name] = item["shape_id"]
    return item


def apply_operations_raw(doc, operations, on_operation=None, *, index=None,
                         compiled: CompiledBatch | None = None, prepared: bool = False, skip_prepare: bool = False,
                         source_content=None,defer_content_proofs=False,mesh_plan=None,mesh_sources=None,style_plan=None,master_plan=None,paragraph_plan=None,page_plan=None):
    plans = (style_plan, master_plan, paragraph_plan, page_plan)
    if prepared or skip_prepare:
        operations = _consume(doc, operations, index, compiled, plans)
    else:
        index = ShapeIndex(doc.ActivePage) if index is None else index
        if compiled is None:
            compiled = compile_batch(operations)
        operations = prepare_operations(doc, operations, index=index, compiled=compiled, style_plan=style_plan,
                                         master_plan=master_plan, paragraph_plan=paragraph_plan, page_plan=page_plan)
        index._prepared = None
    page = index._page
    run = Execution(doc, page, index, PageGeometry.read(doc, page), *plans, mesh_plan,
                    {} if mesh_sources is None else dict(mesh_sources), source_content, defer_content_proofs)
    results = []
    for number, op in enumerate(operations):
        try:
            item = _dispatch(run, compiled.compiled_ops[number], op, number)
            results.append(item)
            if on_operation is not None:
                on_operation(item, len(operations))
        except Exception as exc:
            raise RuntimeError(f"NATIVE_OPERATION_FAILED at {number} ({op['op']}): {exc}") from exc
    # Page lifecycle operations can deliberately remove or reorder the bound page.
    if operations[-1]["op"] not in PAGE_OP_NAMES:
        run.check_page()
    return finish_batch(run, results)
