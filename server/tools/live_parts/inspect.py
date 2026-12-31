# Modified for the CorelDRAW 2019 local fork; see CHANGELOG.md.
"""Native document inspection, preflight and bounded queries."""
from __future__ import annotations

from typing import Any, Literal

from core.contracts import Bounds
from core.production_preflight import assess_document
from core.fonts import glyph_coverage
from core.bitmap_resolution import native_bitmap_resolution
from core.object_query import ObjectQuery, query_snapshot, uses_index
from core.coordinates import PageGeometry
from .common import ToolResult, _error, operation_timeout, session_manager
from .prepare import ShapeIndex, inspect_document_raw


def inspect_document(
    session_id: str,
    page_index: int = 0,
    include_shapes: bool = True,
    max_shapes: int = 500,
    timeout_seconds: float | None = None,
) -> ToolResult:
    """Inspect the bound document; large native reads may request up to 1800 seconds."""
    try:
        timeout=operation_timeout(timeout_seconds)
        def project_snapshot(doc,before_state):
            # execute already reads every page for its before fingerprint. Reuse
            # that complete page state for this bounded response; the separate
            # full after fingerprint still detects changes during inspection.
            result=inspect_document_raw(doc,page_index,include_shapes=False,curve_detail=False)
            if 'symbol_library' in before_state:
                result['symbol_library']=before_state['symbol_library']
            if 'style_sheet' in before_state:
                result['style_sheet']=before_state['style_sheet']
                result['readback_contract_version']=before_state['readback_contract_version']
            if include_shapes:
                page=before_state['pages'][result['current_page']-1]
                shapes=page['shapes']
                returned=shapes[:max_shapes] if max_shapes>=0 else shapes
                result.update(canvas=page['canvas'],layers=page['layers'],shapes=returned,
                              shape_count_returned=len(returned),truncated=len(returned)<len(shapes))
                for key in ('background','master_layers','all_layers','master_shape_ids','master_projection_offset_mm'):
                    if key in page:result[key]=page[key]
            return result
        payload = session_manager.execute(
            session_id,
            project_snapshot,
            with_before_snapshot=True,
            refresh_fingerprint=True,
            timeout=timeout,
        )
        return ToolResult.ok("Document inspection complete", **payload)
    except Exception as exc:
        return _error(exc, "INSPECTION_FAILED")


def preflight_document(session_id: str, expected_page_mm: list[float] | None = None,
                       min_bitmap_dpi: float | None = None, tolerance_mm: float = 0.01,
                       timeout_seconds: float | None = None) -> ToolResult:
    """Check every bound page for dimensions, text overflow, glyphs and bitmap DPI.

    The result status is pass, fail or incomplete; findings include page/object
    locations. No document edits or temporary font objects are made. Omit page
    size and DPI requirements to inventory them. Color inventory is descriptive;
    this structural check does not certify a PDF or judge the artwork visually.
    """
    try:
        def analyze(doc,before):
            # The legacy native DPI getter rounds to whole numbers. Read the
            # actual full image grid, including rotated/cropped/affine bitmaps,
            # on each source page. Only this analysis copy gains the evidence;
            # the transaction's complete before/after snapshots stay intact.
            pages=[]
            for number,page in enumerate(before['pages'],1):
                shapes=list(page['shapes'])
                bitmaps=[(i,s) for i,s in enumerate(shapes) if s.get('native_type')==5]
                if bitmaps:
                    native_page=doc.Pages.Item(number)
                    index=ShapeIndex(native_page)
                    factor=PageGeometry.read(doc,native_page).factor
                    for i,shape in bitmaps:
                        bitmap=dict(shape.get('bitmap',{}))
                        try:
                            bitmap['effective_resolution']=native_bitmap_resolution(index.by_id[shape['shape_id']],factor,
                                bitmap.get('pixel_width'),bitmap.get('pixel_height'))
                        except Exception as exc:
                            bitmap['effective_resolution']=None
                            bitmap['resolution_error']=str(exc)
                        shapes[i]={**shape,'bitmap':bitmap}
                pages.append({**page,'shapes':shapes})
            return assess_document({**before,'pages':pages},expected_page_mm=expected_page_mm,
                min_bitmap_dpi=min_bitmap_dpi,tolerance_mm=tolerance_mm,font_probe=glyph_coverage)
        payload=session_manager.execute(session_id,analyze,with_before_snapshot=True,
            refresh_fingerprint=True,timeout=operation_timeout(timeout_seconds))
        if payload['verification']['before']!=payload['verification']['after']:
            raise RuntimeError('PREFLIGHT_CHANGED_NATIVE_STATE: inspect the bound document before continuing')
        return ToolResult.ok('Document preflight complete',**payload)
    except Exception as exc:
        return _error(exc,'PREFLIGHT_FAILED')


def query_objects(session_id: str, query: ObjectQuery | None = None,
                  timeout_seconds: float | None = None) -> ToolResult:
    """Find object IDs on every page by name, text, native type, layer or region.

    All filters combine with AND. Pages are one-based and nested objects are
    included. Bounds use each page's top-left millimetres. Results follow native
    document order with offset/limit pagination and compact text excerpts.
    Reuse the returned IDs with inspect_objects for detailed geometry or edits.
    This read-only query reuses the full native snapshot and changes no selection.
    """
    try:
        spec=ObjectQuery.model_validate(query or {})
        def project(doc, before, index=None):
            return query_snapshot(before, spec, spatial_index=index)

        payload=session_manager.execute(session_id,project, indexed_snapshot=uses_index(spec),
            with_before_snapshot=True,refresh_fingerprint=True,timeout=operation_timeout(timeout_seconds))
        if payload['verification']['before']!=payload['verification']['after']:
            raise RuntimeError('QUERY_CHANGED_NATIVE_STATE: inspect the bound document before continuing')
        return ToolResult.ok('Object query complete',**payload)
    except Exception as exc:
        return _error(exc,'OBJECT_QUERY_FAILED')


def inspect_objects(session_id: str, shape_ids: list[str] | None = None,
                    text_query: str | None = None, max_shapes: int = 50,
                    include_curve_geometry: bool = False, use_selection: bool = False,
                    region_mm: Bounds | None = None,
                    timeout_seconds: float | None = None) -> ToolResult:
    """Find nested objects by stable IDs or text. Read only requested payloads.

    use_selection reads the bound document's actual native SelectionRange.
    region_mm returns objects whose page-relative bounds intersect that rectangle.
    Empty selection returns no objects; it never expands to the whole document.
    Full-document preservation checks still run. Request detailed nodes only for
    curves you intend to edit; ordinary inspection returns complete native
    geometry signatures instead of sending every coastline vertex to a model.
    Large detailed reads may request a native wait budget up to 1800 seconds.
    """
    try:
        timeout=operation_timeout(timeout_seconds)
        if not 1 <= max_shapes <= 500:
            raise ValueError('max_shapes must be between 1 and 500')
        region = Bounds.model_validate(region_mm).model_dump() if region_mm is not None else None
        def scoped(doc):
            ids = set(shape_ids) if shape_ids is not None else None
            if use_selection:
                selected = {str(shape.StaticID) for shape in doc.SelectionRange}
                ids = selected if ids is None else ids & selected
            value = inspect_document_raw(doc, max_shapes=max_shapes, shape_ids=ids,
                text_query=text_query, curve_detail=include_curve_geometry, region_mm=region)
            if use_selection or region is not None:
                value['scope'] = {'native_selection': use_selection, 'region_mm': region,
                                  'shape_ids': sorted(ids) if ids is not None else None}
            return value
        payload = session_manager.execute(session_id, scoped,
            refresh_fingerprint=True,timeout=timeout)
        return ToolResult.ok('Scoped inspection complete', **payload)
    except Exception as exc:
        return _error(exc, 'INSPECTION_FAILED')
