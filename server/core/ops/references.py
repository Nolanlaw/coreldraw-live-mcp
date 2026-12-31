# Modified for the CorelDRAW 2019 local fork; see CHANGELOG.md.
"""Ordered virtual references, alias reservation and deleted identity tracking."""
from __future__ import annotations

from core.constants import cdr
from core.batch_compiler import creates_shape, CompiledOp
from core.artistic_media import ARTISTIC_CREATE
from core.bitmaps import BITMAP_OPERATION_NAMES, MODE_NAME_TO_ENUM
from core.ops.index import _safe_attr
from core.ops.context import Preflight


_INPUT_CHECK_OPS = frozenset({"shape.group", "connector.create", "fill.copy"})


def require_unique(state: Preflight, alias):
    index = state.index
    if alias in state.virtual or alias in index.by_name or alias in index.by_id or alias in index.replacements:
        raise ValueError(f"New object names must be unique within the page and not collide with a StaticID: {alias}")


def check_references(state: Preflight, instruction: CompiledOp):
    if instruction.creates_name:
        name, op = instruction.op, instruction.payload
        require_unique(state, instruction.creates_name)
        if name == ARTISTIC_CREATE:
            require_unique(state, op["name"] + " control")
        if name.startswith("dimension.create_"):
            require_unique(state, op["name"] + " label")
    if not state.deleted_ids and not state.deleted_aliases:
        return
    index = state.index
    for ref in instruction.references:
        key = ref.value
        if key and (index._current_id(key) in state.deleted_ids or
                    (key not in index.by_id and key in state.deleted_aliases)):
            raise ValueError(f"Target was deleted earlier in this batch: {key}")


def check_inputs(state: Preflight, op, target, native_type):
    name, index, virtual = op["op"], state.index, state.virtual
    # Resolve inputs before reserving the output name. A group or
    # connector cannot refer to itself as an already-created object.
    if name == "shape.group":
        members = set()
        for key in op["shape_ids"]:
            if key in virtual:
                member = ("virtual", key)
            else:
                item = index.resolve_by_target(key)
                member = ("native", str(item.StaticID))
                if _safe_attr(item, "Locked", False) or not _safe_attr(item.Layer, "Editable", True):
                    raise ValueError("Group inputs and their layers must be editable")
            if member in members:
                raise ValueError("Group inputs must be distinct")
            members.add(member)
    if name in {"connector.create", "fill.copy"}:
        for key in ("source_id", "target_id"):
            if key in op and op[key] not in virtual:
                index.resolve_by_target(op[key])
    if target in virtual:
        if name.startswith("text.") and native_type != cdr("cdrTextShape"):
            raise ValueError(f"Target is not editable text: {target}")
        if name.startswith("curve.") and native_type != cdr("cdrCurveShape"):
            raise ValueError(f"Target is not a curve: {target}")
        if name == "connector.set_ports" and native_type != cdr("cdrConnectorShape"):
            raise ValueError(f"Target is not a connector: {target}")
        if name in BITMAP_OPERATION_NAMES:
            if name == "bitmap.rasterize_vector":
                if native_type not in {1, 2, 3, 4, 6}:
                    raise ValueError("Rasterization requires a native vector or editable text source")
            elif native_type != cdr("cdrBitmapShape"):
                raise ValueError("Bitmap operation requires a native bitmap")
            if name in {"bitmap.rasterize_vector", "bitmap.convert_mode"} and MODE_NAME_TO_ENUM[op["mode"]] not in {0,2,3,4,5,6,7}:
                raise ValueError("MODE_NOT_VERIFIED: legacy 16-color and multichannel modes require their dedicated native verifier")


def reserve_result(state: Preflight, op, native_type):
    name, layers = op["op"], state.layers
    virtual, virtual_types = state.virtual, state.virtual_types
    if creates_shape(name):
        if op.get("name"):
            virtual[op["name"]] = None
            virtual_types[op["name"]] = (cdr("cdrConnectorShape") if name == "connector.create" else
                14 if name.startswith('dimension.create_') else
                cdr("cdrTextShape") if name.startswith("text.create_") else
                cdr("cdrGroupShape") if name in {"shape.group","shape.create_code"} else
                cdr("cdrCurveShape") if name in {"shape.create_curve","shape.create_spiral"} else
                cdr("cdrBitmapShape") if name in {"bitmap.import","bitmap.rasterize_vector"} else
                native_type if name in {'shape.duplicate','shape.create_clone'} else
                cdr('cdrPolygonShape') if name == 'shape.create_polygon' else
                cdr("cdrEllipseShape") if name in {"shape.create_ellipse","shape.create_arc","shape.create_pie"} else cdr("cdrRectangleShape"))
        if op.get("layer") and op["layer"] not in layers:
            raise ValueError(f"Layer does not exist: {op['layer']}")


def _dimension_sources(index, deleted_ids):
    dimension_sources = {}
    for key, candidate in index.by_id.items():
        if key in deleted_ids or int(candidate.Type) != 14:
            continue
        d = candidate.Dimension
        sub = d.Angular if int(d.Type) else d.Linear
        for point in [sub.Point1, sub.Point2] + ([sub.Center] if int(d.Type) else []):
            source = point.Shape
            if source is not None:
                dimension_sources.setdefault(str(source.StaticID), set()).add(key)
    return dimension_sources


def mark_deleted(state: Preflight, shape, target, native_type):
    index = state.index
    deleted_ids, deleted_aliases = state.deleted_ids, state.deleted_aliases
    try:effects=shape.Effects if shape is not None else ()
    except AttributeError:
        if hasattr(shape,'_oleobj_'):raise
        effects=()  # Older pure fixtures have no native effects interface.
    if any(int(e.Type) in {3,4} for e in effects):
        raise ValueError('Detach path text before deleting either participant')
    if shape is not None and native_type!=14:
        # Preflight does not mutate the page. Read dimension links
        # once, then account for preceding deletions by identity.
        if state.dimension_sources is None:
            state.dimension_sources = _dimension_sources(index, deleted_ids)
        if any(key not in deleted_ids for key in state.dimension_sources.get(str(shape.StaticID), ())):
            raise ValueError('Delete the associated dimension before deleting its source')
    if shape is None:
        deleted_aliases.add(target)
    else:
        sid = str(shape.StaticID)
        if state.descendants is None:
            state.descendants = {}
            for key, path in index.parent_paths.items():
                for parent in path:
                    state.descendants.setdefault(parent, set()).add(key)
        removed = {sid}.union(state.descendants.get(sid, ()))
        if native_type == 14:
            removed.add(str(shape.Dimension.TextShape.StaticID))
        deleted_ids.update(removed)
        for key in removed:
            if key in index.by_id and index.by_id[key].Name:
                deleted_aliases.add(str(index.by_id[key].Name))
