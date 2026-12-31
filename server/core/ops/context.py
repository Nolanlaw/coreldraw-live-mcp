# Modified for the CorelDRAW 2019 local fork; see CHANGELOG.md.
"""Shared native context, preflight proofs and source identity."""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from core.constants import cdr
from core.batch_compiler import CompiledBatch
from core.coordinates import PageGeometry
from core.appearance import read_native_styles
from core.effects import CREATE_EFFECT_TYPES
from core.native_identity import _same_native
from core.ops.index import _safe_attr, _at, ShapeIndex
from core.ops.snapshot import inspect_document_raw


PORTS = {"top":"cdrTopMiddle", "right":"cdrMiddleRight", "bottom":"cdrBottomMiddle", "left":"cdrMiddleLeft",
         "center":"cdrCenter", "top_left":"cdrTopLeft", "top_right":"cdrTopRight",
         "bottom_left":"cdrBottomLeft", "bottom_right":"cdrBottomRight"}
BITMAP_FILTERS = {'.png': 'cdrPNG', '.jpg': 'cdrJPEG', '.jpeg': 'cdrJPEG',
                  '.bmp': 'cdrBMP', '.tif': 'cdrTIFF', '.tiff': 'cdrTIFF'}
TRACE_TYPES = {'line_art': 'cdrTraceLineArt', 'logo': 'cdrTraceLogo',
               'detailed_logo': 'cdrTraceDetailedLogo', 'clipart': 'cdrTraceClipart',
               'low_quality_image': 'cdrTraceLowQualityImage', 'high_quality_image': 'cdrTraceHighQualityImage',
               'technical': 'cdrTraceTechnical', 'line_drawing': 'cdrTraceLineDrawing'}
NEW_EFFECTS=set(CREATE_EFFECT_TYPES)


def _bitmap_source(op):
    path = Path(op['path'])
    if not path.is_absolute() or not path.is_file() or path.suffix.lower() not in BITMAP_FILTERS:
        raise ValueError('Bitmap source must be an existing absolute PNG, JPEG, BMP or TIFF file')
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    result = digest.hexdigest()
    if op.get('source_sha256') and result != op['source_sha256'].lower():
        raise ValueError('Bitmap source SHA-256 does not match')
    return result


def _clone_native_proof(doc,parent,child,geo):
    """Read an actual clone in its parent's coordinate frame, without editing it."""
    pb,cb=geo.read_bounds(parent),geo.read_bounds(child)
    dx,dy=cb.x-pb.x,cb.y-pb.y
    shifted=PageGeometry(geo.left+dx/geo.factor,geo.top-dy/geo.factor,geo.factor)
    read=lambda shape,frame:inspect_document_raw(doc,shape_ids={str(shape.StaticID)},
        max_shapes=1,curve_detail=False,_geometry=frame)['shapes'][0]
    return {'parent_id':str(parent.StaticID),'child_id':str(child.StaticID),
        'source':read(parent,geo),'at_source':read(child,shifted),
        'source_native_styles':read_native_styles(parent,native_clone=True),
        'dx_mm':dx,'dy_mm':dy}


def _target_id(op):
    return str(op.get("shape_id") or op.get("target") or "")


@dataclass(frozen=True, slots=True)
class _Prepared:
    doc: Any
    page: Any
    thread: int
    batch: CompiledBatch
    inputs: Any
    plans: tuple
    operations: tuple


def _layer(page, name, scope=None):
    if not name:
        return page.ActiveLayer
    collection = page.Layers if scope == 'page' else _safe_attr(page,'AllLayers',page.Layers)
    matches = [layer for layer in collection if str(layer.Name) == name
               and (scope != 'master' or bool(layer.Master))]
    if len(matches) != 1:
        raise ValueError(f"Layer does not exist or is ambiguous: {name}")
    if not bool(matches[0].Editable):
        raise ValueError(f"Layer is locked: {name}")
    return matches[0]


def _position(shape, left, bottom):
    if hasattr(shape, "SetPositionEx"):
        shape.SetPositionEx(cdr("cdrBottomLeft"), left, bottom)
    else:  # Pure Python fixtures only.
        shape.SetPosition(left, bottom)


@dataclass(slots=True)
class Preflight:
    doc: Any
    index: ShapeIndex
    normalized: list
    plans: tuple
    virtual: dict = field(default_factory=dict)
    virtual_types: dict = field(default_factory=dict)
    deleted_ids: set = field(default_factory=set)
    deleted_aliases: set = field(default_factory=set)
    dimension_sources: dict | None = None
    descendants: dict | None = None
    new_layers: set = field(default_factory=set)
    layers: set = field(init=False)

    def __post_init__(self):
        page = self.index._page
        self.layers = {str(layer.Name) for layer in _safe_attr(page, "AllLayers", _safe_attr(page, "Layers", [])) or []}


@dataclass(slots=True)
class Execution:
    doc: Any
    page: Any
    index: ShapeIndex
    geo: PageGeometry
    style_plan: Any
    master_plan: Any
    paragraph_plan: Any
    page_plan: Any
    mesh_plan: Any
    mesh_sources: dict
    source_content: Any
    defer_content_proofs: bool

    def check_page(self):
        number = self.index.page_number
        try:
            current = _at(self.doc.Pages, number)
        except (IndexError, KeyError) as exc:
            raise ValueError("Bound page is missing during execution") from exc
        if int(self.page.Index) != number or not _same_native(current, self.page):
            raise ValueError("Bound page identity changed during execution")

    def checked_target(self, instruction, op):
        """Check primary and secondary selectors, including virtual names."""
        self.check_page()
        index = self.index
        primary = instruction.target_ref
        shape = index.resolve_op_target(op) if primary else None
        if shape is not None:
            index.require_live(shape, op.get("target") or primary.value)
        if len(instruction.references) > int(primary is not None):
            for ref in instruction.references:
                if ref is primary:
                    continue
                other = index.resolve_by_id(ref.value) if ref.kind == "static_id" else index.resolve(ref.value)
                if other is not shape:
                    index.require_live(other, ref.value)
        return shape


@dataclass(slots=True)
class Step:
    run: Execution
    op: dict
    shape: Any
    item: dict

    def recheck(self):
        """A native setter can invalidate its own handle before the next setter."""
        self.run.check_page()
        self.run.index.require_live(self.shape, self.op.get("target") or self.op.get("shape_id"))
