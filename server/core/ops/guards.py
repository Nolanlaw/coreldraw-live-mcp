# Modified for the CorelDRAW 2019 local fork; see CHANGELOG.md.
"""Native operation preconditions. No setters are called during preflight."""
from __future__ import annotations

from core.constants import cdr, SOURCE
from core.codes import code_geometry
from core.dimensions import DIMENSION_OPS, preflight_dimension
from core.coordinates import PageGeometry
from core.geometry import resolve_node
from core.mesh_fills import MESH_FILL_OPS, preflight_mesh
from core.mesh_node_native import MESH_NODE_OP
from core.artistic_media import ARTISTIC_CREATE
from core.artistic_media_edit import ARTISTIC_EDIT, preflight_calligraphic
from core.advanced_fills import ADVANCED_FILL_OPS, preflight_fill
from core.text_flow import TEXT_FLOW_OP_NAMES, preflight_link_frames, preflight_unlink_frame, read_text_flow_state
from core.node_topology import NODE_TOPOLOGY_OP_NAMES, preflight_node_topology
from core.clones import read_clone_state, CLONE_OP_NAMES, preflight_clone
from core.symbols import SYMBOL_OP_NAMES, preflight_symbol
from core.repetition import preflight_repetition
from core.layout import LAYOUT_OP_NAMES, preflight_layout, resolve_layer, unique_layer_name
from core.tables import read_table, preflight_table, TABLE_OP_NAMES
from core.text_path import (
    TEXT_PATH_OP_NAMES, preflight_fit_to_path, preflight_path_options, preflight_detach_from_path,
    read_text_path_state,
)
from core.bitmaps import BITMAP_OPERATION_NAMES, preflight_bitmap
from core.effects import selected_effect, EFFECT_LIFECYCLE
from core.ops.index import _safe_attr, _walk_shapes
from core.ops.curves import _curve_signature
from core.ops.context import NEW_EFFECTS, _bitmap_source, _layer, Preflight
from core.ops.references import mark_deleted


_CREATION_OPS = frozenset({ARTISTIC_CREATE}).union(TABLE_OP_NAMES, SYMBOL_OP_NAMES)
_LAYER_OPS = frozenset({"layer.create", "layer.set_flags", "shape.move_to_layer"}).union(LAYOUT_OP_NAMES)
_GEOMETRY_OPS = frozenset({"shape.create_code", "effect.bake"}).union(DIMENSION_OPS, NEW_EFFECTS)
_STRUCTURE_OPS = frozenset({
    "shape.duplicate", "shape.order", "text.set_style", "powerclip.add", "powerclip.extract",
    "shape.ungroup", "shape.align",
})
_IMPORT_BOOL_OPS = frozenset({"bitmap.import", "bitmap.trace", "shape.boolean"})
_SIMPLE_TRANSFORM_OPS = frozenset({
    "shape.move", "shape.resize", "shape.set_bounds", "shape.rotate", "shape.flip", "shape.skew",
})
# These operations need only the common native target checks.
_SIMPLE_NATIVE_OPS = _SIMPLE_TRANSFORM_OPS | {
    "fill.set_rgb", "fill.set_cmyk", "fill.remove", "transparency.set_uniform", "transparency.remove",
}


def check_creation(state: Preflight, op, shape):
    name, doc, index = op['op'], state.doc, state.index
    normalized, layers = state.normalized, state.layers
    if name == ARTISTIC_CREATE:
        if len(normalized) != 1:
            raise ValueError('Create a native calligraphic stroke in its own batch')
        if op.get('layer') and op['layer'] not in layers:
            raise ValueError('Layer does not exist')
        if not bool(_layer(doc.ActivePage,op.get('layer','')).Editable):
            raise ValueError('Target artistic-media layer is locked')
    if name in TABLE_OP_NAMES:
        source=shape
        if name!='table.create' and (source is None or index.parent_paths[str(source.StaticID)]):
            raise ValueError('Inspect an existing top-level table before editing it')
        table = read_table(source, PageGeometry.read(doc, doc.ActivePage)) if source is not None else None
        preflight_table(op, table)
        if op.get('layer') and op['layer'] not in layers:raise ValueError('Layer does not exist')
        if name=='table.create' and not bool(_layer(doc.ActivePage,op.get('layer','')).Editable):
            raise ValueError('Target table layer is locked')
    if name in SYMBOL_OP_NAMES:
        if len(normalized)!=1:raise ValueError('Change symbol relationships in their own batch')
        source=shape
        if source is not None and index.parent_paths[str(source.StaticID)]:
            raise ValueError('Symbol operations require a top-level source')
        preflight_symbol(source,op,doc,PageGeometry.read(doc,doc.ActivePage))
        if op.get('layer') and op['layer'] not in layers:raise ValueError('Layer does not exist')


def _check_symbol_ancestors(index, shape):
    for parent in index.parent_paths[str(shape.StaticID)]:
        if parent in index.by_id and int(index.by_id[parent].Type) == 23:
            raise ValueError('Edit a symbol definition rather than its generated instance contents')


def _check_relationships(state, op, shape):
    name, doc, index, normalized = op['op'], state.doc, state.index, state.normalized
    if name == ARTISTIC_EDIT:
        if len(normalized) != 1 or shape is None:
            raise ValueError('Edit an existing native calligraphic stroke in its own batch')
        pair=preflight_calligraphic(shape,doc,lambda value:_curve_signature(value,PageGeometry.read(doc,doc.ActivePage)))
        if any(str(value.StaticID) not in index.by_id or index.parent_paths[str(value.StaticID)] for value in pair):
            raise ValueError('Inspect a top-level calligraphic group and its control on the bound page')
        for value in pair:
            relation=read_clone_state(value)
            if relation['is_clone'] or relation['clone_ids']:
                raise ValueError('Resolve clone relationships before editing this native stroke')
    if name in MESH_FILL_OPS or name == MESH_NODE_OP:
        if len(normalized) != 1 or shape is None or index.parent_paths[str(shape.StaticID)]:
            raise ValueError('Change an existing top-level Mesh target in its own batch')
        preflight_mesh(shape, op)
    if shape is not None:
        _check_symbol_ancestors(index, shape)
    if name=='shape.step_repeat':
        if len(normalized)!=1 or shape is None or index.parent_paths[str(shape.StaticID)]:
            raise ValueError('Repeat an existing top-level object in its own batch')
        preflight_repetition([s for s,_ in _walk_shapes([shape])],op,index.by_name.keys() | index.by_id.keys(),current_count=len(index.by_id))
    if name in CLONE_OP_NAMES:
        if len(normalized)!=1 or shape is None:raise ValueError('Inspect existing objects and change clone relationships in their own batch')
        preflight_clone(shape,op,doc,PageGeometry.read(doc,doc.ActivePage))
        if int(shape.Type)==7:raise ValueError('Inspect and validate nested clone components before cloning a group')
        if index.parent_paths[str(shape.StaticID)]:raise ValueError('Clone operations require a top-level target')


def _check_clones(name, shape, index):
    relation = read_clone_state(shape)
    children = relation["clone_ids"]
    if not children and not relation["is_clone"]:
        return
    if name in MESH_FILL_OPS or name == MESH_NODE_OP:
        raise ValueError('Resolve clone relationships before Mesh conversion or regridding')
    if (any(key not in index.by_id for key in children)
            or (relation["is_clone"] and relation["clone_parent_id"] not in index.by_id)):
        raise ValueError('Inspect clone relationships on other pages before this edit')
    if name == "shape.delete":
        raise ValueError('Resolve linked clone relationships before deleting a participant')


def _check_text_path(state, op, shape):
    doc, index, normalized, name = state.doc, state.index, state.normalized, op["op"]
    if len(normalized)!=1:raise ValueError('Change a text-path relationship in its own batch')
    if shape is None:raise ValueError('Inspect existing text and path objects before fitting')
    if name=='text.fit_to_path':
        other=index.resolve_op_target({"shape_id":op.get("path_shape_id"),"target":op.get("path_target")})
        preflight_fit_to_path(shape,other,op,doc)
        op = dict(op, path_shape_id=str(other.StaticID))
        if int(shape.Effects.Count) or int(other.Effects.Count):
            raise ValueError('Inspect and resolve existing effects before fitting text')
    else:
        validator=preflight_path_options if name=='text.path_options' else preflight_detach_from_path
        validator(shape,op,doc)
        relationship=read_text_path_state(shape,doc,PageGeometry.read(doc,doc.ActivePage))
        other=index.resolve(relationship['path_shape_id'])
        controls=[e for e in other.Effects if int(e.Type)==4]
        if int(shape.Effects.Count)!=1 or int(other.Effects.Count)!=1 or len(controls)!=1 or int(controls[0].ControlPath.Effects.Count)!=1:
            raise ValueError('Resolve compound effects or multiple path labels before this edit')
    participants=(str(shape.StaticID),str(other.StaticID))
    if any(key not in index.by_id or index.parent_paths[key] for key in participants):
        raise ValueError('Text-path operations require top-level objects on the bound page')
    if str(shape.Layer.Name)!=str(other.Layer.Name):raise ValueError('Text and path must share a layer')
    if bool(other.Locked) or not bool(other.Layer.Editable):raise ValueError('Controlling path is locked')
    if name=='text.detach_from_path' and int(other.Type)==3 and int(other.Curve.SubPaths.Count)!=1:
        raise ValueError('Separating a compound path also splits its subpaths; inspect it first')
    return op


def _check_text_flow(state, op, shape):
    name, index, normalized = op["op"], state.index, state.normalized
    if len(normalized)!=1:raise ValueError('Perform a text link or detach in its own batch')
    if shape is None:raise ValueError('Inspect existing paragraph frames before linking')
    if name=='text.link_frames':
        other=index.resolve(op['target_shape_id']);preflight_link_frames(shape,other)
    else:preflight_unlink_frame(shape)
    participants=read_text_flow_state(shape)['chain_shape_ids']
    if name=='text.link_frames':participants.append(str(other.StaticID))
    if any(key not in index.by_id or index.parent_paths[key] for key in participants):
        raise ValueError('Text flow currently requires top-level frames on the bound page')


def _check_effect_target(state, op, shape, native_type):
    name, index, normalized = op["op"], state.index, state.normalized
    if name in EFFECT_LIFECYCLE:
        chosen_effect=selected_effect(shape,op)
        if name=='effect.bake' and index.parent_paths[str(shape.StaticID)]:
            raise ValueError('Bake a top-level deformation source')
        if name=='effect.separate' and int(chosen_effect.Type)==5:
            if len(normalized)!=1 or index.parent_paths[str(shape.StaticID)]:
                raise ValueError('Separate a top-level shadow in its own batch')
    if name=='effect.create_contour' or name in NEW_EFFECTS:
        if native_type not in {1,2,3,4} or index.parent_paths[str(shape.StaticID)]:
            raise ValueError('Effect requires a top-level rectangle, ellipse, polygon or curve')
        if int(shape.Effects.Count):raise ValueError('Target already has an effect; inspect and resolve its existing effects first')
        if name=='effect.create_envelope' and native_type!=3:raise ValueError('Envelope currently requires a native curve source')


def _editable_type(shape, target):
    native_type = int(shape.Type)
    if _safe_attr(shape, "Locked", False):
        raise ValueError(f"Target is locked: {target}")
    if not _safe_attr(shape.Layer, "Editable", True):
        raise ValueError(f'Target layer is locked: {target}')
    return native_type


def _check_native(state, op, shape, target):
    name, index, doc, virtual = op["op"], state.index, state.doc, state.virtual
    native_type = _editable_type(shape, target)
    if name.startswith("text.") and int(shape.Type) != cdr("cdrTextShape"):
        raise ValueError(f"Target is not editable text: {target}")
    if name in {"curve.set_paths","curve.node_move","curve.node_set_type"} and int(shape.Type) != cdr("cdrCurveShape"):
        raise ValueError(f"Target is not a curve: {target}")
    if name in {'curve.node_move','curve.node_set_type'}:resolve_node(shape,op)
    if name in NODE_TOPOLOGY_OP_NAMES:preflight_node_topology(shape,op)
    if name in BITMAP_OPERATION_NAMES:
        preflight_bitmap(shape,op)
        if index.parent_paths[str(shape.StaticID)]:raise ValueError('Bitmap edits require a top-level source')
    if name in ADVANCED_FILL_OPS and not (name=='fill.copy' and op['source_id'] in virtual):
        preflight_fill(shape,op,doc.Application,index.resolve(op['source_id']) if name=='fill.copy' else None)
    if name.startswith('effect.'):
        _check_effect_target(state, op, shape, native_type)
    if name == "connector.set_ports" and int(shape.Type) != cdr("cdrConnectorShape"):
        raise ValueError(f"Target is not a connector: {target}")
    if name == "shape.move_to_layer":
        if index.parent_paths[str(shape.StaticID)]:
            raise ValueError("Move the containing group instead of extracting a nested object")
        if not bool(_safe_attr(shape.Layer, "Editable", True)):
            raise ValueError(f"Source layer is locked: {target}")
    if name == "bitmap.trace":
        if int(shape.Type) != cdr("cdrBitmapShape"):
            raise ValueError("Native trace requires a bitmap object")
        if index.parent_paths[str(shape.StaticID)]:
            raise ValueError("Native trace requires a top-level bitmap")
        if not bool(_safe_attr(shape.Layer, "Editable", True)):
            raise ValueError("Bitmap source layer is locked")
    return native_type


def check_simple_native(index, name, shape, target):
    _check_symbol_ancestors(index, shape)
    _check_clones(name, shape, index)
    return _editable_type(shape, target)


def check_target(state: Preflight, op, shape, target, native_type):
    name, index = op['op'], state.index
    if shape is not None and name.startswith('text.') and name!='text.set_paragraph':
        from core.paragraph_markers import has_inline_markers
        if has_inline_markers(shape):
            raise ValueError('PARAGRAPH_MARKER_EDIT_UNSUPPORTED: inspect paragraph_markers; ordinary text ranges do not address synthetic bullet/drop-cap characters')
    _check_relationships(state, op, shape)
    if shape is not None:
        _check_clones(name, shape, index)
    if name in TEXT_PATH_OP_NAMES:
        op = _check_text_path(state, op, shape)
    if name in TEXT_FLOW_OP_NAMES:
        _check_text_flow(state, op, shape)
    if shape is not None:
        native_type = _check_native(state, op, shape, target)
    if name == "outline.set" and native_type == cdr("cdrConnectorShape") and SOURCE.get("major") == 21:
        raise ValueError("HOST_LIMITATION: Corel 2019 connector outline setters report faults after partial changes; keep its default style")
    if name == "shape.delete":
        mark_deleted(state, shape, target, native_type)
    return op, native_type


def check_layers(state, op):
    name, doc, normalized = op["op"], state.doc, state.normalized
    layers, new_layers = state.layers, state.new_layers
    if name == "layer.create":
        if op.get('scope') == 'master':
            if len(normalized) != 1:raise ValueError('Create a master layer in its own batch')
            unique_layer_name(doc,doc.ActivePage,op['name'],'master')
        if op["name"] in layers:
            raise ValueError("Layer already exists")
        layers.add(op["name"])
        new_layers.add(op["name"])
    if name in LAYOUT_OP_NAMES:
        if len(normalized) != 1:raise ValueError('Manage layer structure or document background in its own batch')
        preflight_layout(doc,doc.ActivePage,op)
    if name == "shape.move_to_layer":
        if op["layer"] not in layers:
            raise ValueError(f"Layer does not exist: {op['layer']}")
        if op["layer"] not in new_layers:
            _layer(doc.ActivePage, op["layer"],op.get('layer_scope'))
    if name == 'layer.set_flags':
        if len(normalized)!=1:raise ValueError('Change layer flags in their own batch')
        resolve_layer(doc,doc.ActivePage,op['layer'],op.get('scope') or 'page')


def check_geometry(state, op, shape, target):
    name, doc, index, normalized, virtual = op["op"], state.doc, state.index, state.normalized, state.virtual
    if name == 'shape.create_code':
        # Resolve dependencies, checksums and encoder capacity before the
        # command group starts, including when an earlier op creates a layer.
        code_geometry(op)
    if name in DIMENSION_OPS:
        if len(normalized)!=1:raise ValueError('Create or edit an associative dimension in its own batch')
        for point in op.values():
            if isinstance(point, dict) and "shape_id" in point:
                index.resolve_by_id(point["shape_id"])
        preflight_dimension(op,index,PageGeometry.read(doc,doc.ActivePage))
    if name=='effect.bake' and len(normalized)!=1:raise ValueError('Bake a deformation in its own batch')
    if name in NEW_EFFECTS:
        for key in ('other_shape_id','template_id'):
            reference=op.get(key)
            if reference and reference not in virtual:
                other=index.resolve(reference)
                if target and shape is not None and str(other.StaticID)==str(shape.StaticID):raise ValueError('Effect source and reference must differ')
                if bool(other.Locked) or not bool(other.Layer.Editable):raise ValueError('Effect reference is locked')
                if index.parent_paths[str(other.StaticID)] or int(other.Effects.Count):raise ValueError('Effect reference must be a top-level object without effects')
                if key=='template_id' and (int(other.Type)!=3 or int(other.Curve.SubPaths.Count)!=1 or not other.Curve.SubPaths(1).Closed or int(other.Curve.Nodes.Count)!=4):
                    raise ValueError('Envelope template must be a closed four-node curve')


def check_structure(state, op, shape, target):
    name, index, normalized, virtual = op["op"], state.index, state.normalized, state.virtual
    if name == 'shape.duplicate' and target not in virtual:
        if index.parent_paths[str(shape.StaticID)]:raise ValueError('Duplicate a top-level object or its containing group')
        if int(shape.Type)==cdr('cdrGroupShape') and len(normalized)!=1:raise ValueError('Duplicate a group in its own batch')
    if name == 'shape.order' and len(normalized)!=1:
        raise ValueError('Change object order in its own batch')
    if name == 'shape.order' and op.get('reference_id'):
        reference=index.resolve(op['reference_id'])
        if str(reference.StaticID)==str(shape.StaticID):raise ValueError('Ordering needs a distinct reference')
        if index.parent_paths[str(shape.StaticID)]!=index.parent_paths[str(reference.StaticID)] or str(shape.Layer.Name)!=str(reference.Layer.Name):
            raise ValueError('Relative order requires objects in the same parent/layer')
    if name == 'text.set_style' and shape is not None and 'start' in op:
        if op['start']+op['count']>len(str(shape.Text.Story.Text)):raise ValueError('Character range exceeds story')
    if name in {'powerclip.add', 'powerclip.extract', 'shape.ungroup'}:
        _check_hierarchy(state, op, shape)
    if name=='shape.align' and op['reference']=='shape':
        reference=index.resolve(op['reference_id'])
        if str(reference.StaticID)==str(shape.StaticID):raise ValueError('Alignment needs a distinct reference')


def _check_hierarchy(state, op, shape):
    name, index, normalized = op["op"], state.index, state.normalized
    if len(normalized)!=1:raise ValueError('Change hierarchy in its own batch')
    if index.parent_paths[str(shape.StaticID)]:raise ValueError('Hierarchy operations require a top-level target')
    if name=='powerclip.add':
        container=index.resolve(op['container_id'])
        if str(container.StaticID)==str(shape.StaticID):raise ValueError('A PowerClip cannot contain itself')
        if int(container.Type) not in (1,2,3,4) or index.parent_paths[str(container.StaticID)]:
            raise ValueError('PowerClip container must be a top-level native vector shape')
        if bool(container.Locked) or not bool(container.Layer.Editable):raise ValueError('PowerClip container is locked')
        if str(shape.Layer.Name)!=str(container.Layer.Name):raise ValueError('PowerClip inputs must share a layer')
    elif name=='powerclip.extract':
        clip=_safe_attr(shape,'PowerClip')
        if clip is None or int(clip.Shapes.Count)==0:raise ValueError('Target has no PowerClip contents')
    elif int(shape.Type)!=cdr('cdrGroupShape'):raise ValueError('Ungroup requires a native group')


def check_import_and_boolean(state, op):
    name, doc, index, normalized, new_layers = op["op"], state.doc, state.index, state.normalized, state.new_layers
    if name == "bitmap.import":
        _bitmap_source(op)
        if op.get("layer") and op["layer"] not in new_layers:
            _layer(doc.ActivePage, op["layer"])
    if name == "bitmap.trace":
        if len(normalized) != 1:
            raise ValueError("Trace a bitmap in its own batch")
    if name == "shape.boolean":
        if len(normalized) != 1:
            raise ValueError("Perform a boolean operation in its own batch")
        source, target_shape = index.resolve(op['source_id']), index.resolve(op['target_id'])
        if str(source.StaticID) == str(target_shape.StaticID):
            raise ValueError('Boolean source and target must be distinct')
        supported = {cdr('cdrRectangleShape'), cdr('cdrEllipseShape'), cdr('cdrCurveShape'), cdr('cdrPolygonShape')}
        for item in (source, target_shape):
            if int(item.Type) not in supported or index.parent_paths[str(item.StaticID)]:
                raise ValueError('Boolean inputs must be top-level vector shapes')
            if bool(_safe_attr(item, 'Locked', False)) or not bool(_safe_attr(item.Layer, 'Editable', True)):
                raise ValueError('Boolean inputs and their layers must be editable')
