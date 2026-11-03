# Modified for the CorelDRAW 2019 local fork; see CHANGELOG.md.
"""Compact, model-friendly MCP surface for safe live CorelDRAW editing."""

from __future__ import annotations

import os
import hashlib
import shutil
import tempfile
import json
from pathlib import Path
from typing import Any
from typing import Literal
from pydantic import ValidationError

from core.models import ToolResult
from core.operations import apply_operations_raw, inspect_document_raw, prepare_operations, font_reports, ShapeIndex
from core.sessions import session_manager, semantic_document, _state_fingerprint
from core.connection import get_connection,operation_timeout
from core.constants import SOURCE
from core.contracts import Operation, validate_batch, BATCH, Bounds, PDFOptions
from core.journal import get_journal
from core.verification import differences, reopened_content, check_patch
from core.production_preflight import assess_document
from core.fonts import glyph_coverage
from core.bitmap_resolution import native_bitmap_resolution
from core.object_query import ObjectQuery, query_snapshot
from core.coordinates import PageGeometry
from tools import export as export_tools


def _error(exc: Exception, code: str = "COREL_OPERATION_FAILED") -> ToolResult:
    if isinstance(exc,ValidationError):
        errors=exc.errors(include_url=False,include_input=False,include_context=False)
        text='Invalid operation parameters: '+'; '.join(
            '.'.join(str(x) for x in row['loc'])+': '+
            (row['msg'].partition(' does not match any of the expected tags')[0]+' is unsupported; consult corel_capabilities'
             if row['type']=='union_tag_invalid' else row['msg']) for row in errors)
        return ToolResult.fail(text,code=code,retryable=False,details={'validation_errors':errors})
    text = str(exc)
    # A timeout is not evidence that a write did not occur.
    retryable = False
    if "Revision conflict" in text or "changed outside this MCP session" in text:
        code = "REVISION_CONFLICT"
    elif "no longer open" in text:
        code = "DOCUMENT_CLOSED"
    elif "Unknown or expired" in text:
        code = "SESSION_NOT_FOUND"
    return ToolResult.fail(text, code=code, retryable=retryable)


def _validated_destination(
    destination_path: str,
    *,
    suffixes: set[str],
    overwrite: bool,
) -> Path:
    path = Path(destination_path).expanduser()
    if not path.is_absolute():
        raise ValueError("destination_path must be absolute")
    path = path.resolve(strict=False)
    if path.suffix.lower() not in suffixes:
        raise ValueError(f"destination_path must end with one of: {', '.join(sorted(suffixes))}")
    output_root = os.environ.get("COREL_OUTPUT_ROOT", "").strip()
    if output_root:
        root = Path(output_root).expanduser().resolve(strict=False)
        try:
            path.relative_to(root)
        except ValueError as exc:
            raise PermissionError(f"Destination is outside COREL_OUTPUT_ROOT: {root}") from exc
    if path.exists() and not overwrite:
        raise FileExistsError(f"Destination already exists: {path}")
    return path


def corel_status() -> ToolResult:
    """Return CorelDRAW connection health and all currently open documents."""
    try:
        docs = session_manager.list_documents()
        connection = get_connection()
        return ToolResult.ok("CorelDRAW is connected", connected=True, documents=docs,
                             version=connection.status.version, instance_id=connection.status.instance_id,
                             constants=SOURCE)
    except Exception as exc:
        return _error(exc, "COREL_NOT_CONNECTED")


def list_open_documents() -> ToolResult:
    """List open CorelDRAW documents before choosing one for a live-edit session."""
    try:
        docs = session_manager.list_documents()
        return ToolResult.ok(f"Found {len(docs)} open document(s)", documents=docs)
    except Exception as exc:
        return _error(exc)


def attach_active_document() -> ToolResult:
    """Attach to the document currently active in CorelDRAW; never creates or opens a document."""
    try:
        session = session_manager.attach_active("edit_active")
        return ToolResult.ok("Attached to the active CorelDRAW document", **session.public())
    except Exception as exc:
        return _error(exc, "ATTACH_FAILED")


def attach_open_document(name_or_path: str) -> ToolResult:
    """Attach to a specifically named document that is already open in CorelDRAW."""
    try:
        session = session_manager.attach_by_name(name_or_path, "edit_file")
        return ToolResult.ok("Attached to the requested CorelDRAW document", **session.public())
    except Exception as exc:
        return _error(exc, "ATTACH_FAILED")


def open_existing_document(path: str) -> ToolResult:
    """Open and bind an existing absolute CDR path, or reuse its open document.

    The file is not edited or saved by this call. For a protected source, save
    the opened document to a new path before making changes. If opening times out,
    inspect list_open_documents before trying again.
    """
    try:
        session, opened_new = session_manager.open_file(path)
        return ToolResult.ok('Opened or attached the existing CorelDRAW document',
                             opened_new=opened_new, **session.public())
    except Exception as exc:
        return _error(exc, 'OPEN_DOCUMENT_FAILED')


def create_new_document(width_mm: float, height_mm: float) -> ToolResult:
    """Explicitly create a blank CorelDRAW document and return its create_new session."""
    try:
        session = session_manager.create_new(width_mm, height_mm)
        return ToolResult.ok("Created a new CorelDRAW document", **session.public())
    except Exception as exc:
        return _error(exc, "CREATE_DOCUMENT_FAILED")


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
        payload=session_manager.execute(session_id,lambda doc,before:query_snapshot(before,spec),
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


def analyze_reference_image(
    source_path: str, destination_path: str, page_width_mm: float = 210,
    palette_colors: int | None = 16, engine: Literal['none','rapidocr-v6','rapidocr-v4'] = 'rapidocr-v6',
    compare_engine: Literal['none','rapidocr-v6','rapidocr-v4'] = 'none',
    include_regions: bool = True, max_regions: int = 5000, simplify_mm: float = 0,
    text_exclusions: list[list[list[float]]] | None = None, overwrite: bool = False,
) -> ToolResult:
    """Analyze a reference image without changing CorelDRAW or the source file.

    Write complete pixel-cell polygons with true holes, RGBA, OCR quadrilaterals
    and uncertainty to JSON. Coordinates are top-left millimetres. Review the
    source and correct labels/symbols before claiming a complete reconstruction;
    OCR confidence and agreement are not accuracy. Text is excluded from region
    tracing only through explicit reviewed pixel quadrilaterals. Region limits
    return is_truncated and an incomplete count. Raster analysis can use
    engine='none'; OCR engines require extra dependencies and model files described
    in docs/TROUBLESHOOTING.md.
    """
    try:
        from core.image_reconstruction import analyze_image
        source=Path(source_path).expanduser()
        if not source.is_absolute() or not source.is_file():raise ValueError('source_path must be an existing absolute image path')
        destination=_validated_destination(destination_path,suffixes={'.json'},overwrite=overwrite)
        if destination==source.resolve():raise ValueError('Analysis must not overwrite the source')
        result=analyze_image(source,page_width_mm=page_width_mm,palette_colors=palette_colors,
            include_regions=include_regions,engine=engine,compare_engine=compare_engine,
            max_regions=max_regions,simplify_mm=simplify_mm,text_exclusions=text_exclusions)
        encoded=json.dumps(result,ensure_ascii=False,allow_nan=False).encode('utf8')
        destination.parent.mkdir(parents=True,exist_ok=True)
        with destination.open('wb' if overwrite else 'xb') as handle:handle.write(encoded)
        ocr=result.get('ocr') or {}
        return ToolResult.ok('Image analysis saved; source review precedes final reconstruction',
            analysis_path=str(destination),analysis_sha256=hashlib.sha256(encoded).hexdigest(),
            source=result['source'],coordinates=result['coordinates'],palette=result['palette'],
            returned_regions_count=result['returned_regions_count'],is_truncated=result['is_truncated'],
            region_count_complete=result['region_count_complete'],ocr=ocr,
            limitations=result['limitations'])
    except Exception as exc:return _error(exc,'IMAGE_ANALYSIS_FAILED')


def apply_operation_file(
    session_id: str, expected_revision: int, label: str, operations_path: str,
    source_sha256: str, request_id: str, offset: int = 0, count: int = 250,
    page_id: str | None = None, timeout_seconds: float | None = None,
    response_scope: Literal['changed','document'] = 'changed', record_process: bool | None = None,
) -> ToolResult:
    """Apply one explicit slice of a reviewed JSON operation list through apply_operations.

    Hash the exact UTF-8 file bytes, then supply that SHA256 on every batch.
    The same typed validation, document/page identity, revision, preservation,
    journal and native single writer are used. This tool executes no scripts.
    Keep request_id stable on retries and reconcile unknown outcomes first.
    """
    try:
        source=Path(operations_path).expanduser()
        if not source.is_absolute() or source.suffix.lower()!='.json' or not source.is_file():
            raise ValueError('operations_path must be an existing absolute .json file')
        if offset<0 or not 1<=count<=250:raise ValueError('offset must be nonnegative; count must be1..250')
        encoded=source.read_bytes()
        if hashlib.sha256(encoded).hexdigest()!=source_sha256.lower():raise ValueError('Operation file changed; review and hash the current file')
        operations=json.loads(encoded.decode('utf-8-sig'))
        if not isinstance(operations,list) or offset>=len(operations):raise ValueError('File must contain an operation list with the requested offset')
        batch=validate_batch(operations[offset:offset+count])
        return apply_operations(session_id,expected_revision,label,batch,request_id,page_id=page_id,
            timeout_seconds=timeout_seconds,response_scope=response_scope,record_process=record_process)
    except Exception as exc:return _error(exc,'OPERATION_FILE_FAILED')


def apply_operations(
    session_id: str,
    expected_revision: int,
    label: str,
    operations: list[Operation],
    request_id: str,
    page_id: str | None = None,
    allowed_changes: list[dict[str, Any]] | None = None,
    timeout_seconds: float | None = None,
    response_scope: Literal['changed', 'document'] = 'changed',
    record_process: bool | None = None,
) -> ToolResult:
    """Apply a typed, verified batch in page-relative mm. Keep request_id stable on retries.

    A timeout returns OUTCOME_UNKNOWN; query get_operation_status and never
    submit the same edit with a new ID merely because its reply was delayed.
    """
    try:
        session = session_manager.get(session_id)
        timeout_seconds=operation_timeout(timeout_seconds)
        operations = validate_batch(operations)
        body = {"session_id": session_id, "page_id": page_id or session.page_id,
                "expected_revision": expected_revision, "label": label,
                "operations": operations, "allowed_changes": allowed_changes}
        journal = get_journal()
        progress = {"phase": "queued"}
        prepared_index=None
        prepared_content=None
        prepared_mesh=None
        prepared_style=None
        prepared_master=None
        prepared_paragraph=None
        prepared_page=None
        row, fresh = journal.claim(request_id, body)
        if not fresh:
            if row["status"] == "committed":
                return ToolResult.ok("Request already committed; no second write", request_id=request_id,
                                     deduplicated=True, **row["result"])
            return ToolResult.fail(f"Request has status {row['status']}; inspect its receipt before continuing",
                                   code="REQUEST_ALREADY_RECORDED", details={"request_id": request_id, "status": row["status"]})

        def preflight(doc,before_document):
            nonlocal prepared_index,prepared_content,prepared_mesh,prepared_style,prepared_master,prepared_paragraph,prepared_page
            progress["phase"] = "preflight"
            if page_id is not None and page_id != session.page_id:
                raise RuntimeError("PAGE_CONFLICT: the request targets a different bound page")
            prepared_index=ShapeIndex(doc.ActivePage)
            from core.pages import PAGE_OP_NAMES,prepare_page_change
            if operations[0]['op'] in PAGE_OP_NAMES:
                if len(operations)!=1 or allowed_changes is not None:
                    raise ValueError('Page lifecycle uses one complete document intent; omit allowed_changes')
                prepared_page=prepare_page_change(doc,before_document,operations[0],session.page_index)
            if operations[0]['op']=='text.set_paragraph':
                if allowed_changes is not None:raise ValueError('Paragraph formatting uses complete intent; omit allowed_changes')
                from core.paragraph_formatting import prepare_paragraph_change
                op=operations[0];target=op.get('shape_id') or op.get('target')
                prepared_paragraph=prepare_paragraph_change(doc,before_document,op,prepared_index.resolve(target))
            from core.named_styles import NAMED_STYLE_OPS
            if operations[0]['op']=='layer.set_master':
                if allowed_changes is not None:raise ValueError('Layer ownership uses complete cross-page intent; omit allowed_changes')
                from core.master_conversion import prepare_master_conversion
                prepared_master=prepare_master_conversion(doc,before_document,operations[0])
            if operations[0]['op'] in NAMED_STYLE_OPS:
                if allowed_changes is not None:raise ValueError('Named-style transactions use complete resource and reference intent; omit allowed_changes')
                from core.style_object_verification import prepare_style_change
                op=operations[0];target=op.get('shape_id') or op.get('target')
                prepared_style=prepare_style_change(doc,before_document,op,prepared_index.resolve(target) if target else None)
            prepare_operations(doc, operations,index=prepared_index,
                               **({'style_plan':prepared_style} if prepared_style is not None else {}),
                               **({'master_plan':prepared_master} if prepared_master is not None else {}),
                               **({'paragraph_plan':prepared_paragraph} if prepared_paragraph is not None else {}),
                               **({'page_plan':prepared_page} if prepared_page is not None else {}))
            # Full copy proofs may export embedded paints in a scratch CDR.
            # Read source proof before BeginCommandGroup, never inside it.
            op=operations[0]
            if op['op'] == 'fill.set_mesh_nodes':
                from core.mesh_node_native import prepare_mesh_node_plan
                source=prepared_index.resolve(op.get('shape_id') or op.get('target'))
                prepared_mesh=prepare_mesh_node_plan(source,op,doc)
            if op['op'] in {'symbol.define','symbol.detach','shape.step_repeat'}:
                from core.symbol_readback import read_symbol_content
                source=prepared_index.resolve(op.get('shape_id') or op.get('target'))
                roots=list(source.Shapes) if op['op']=='symbol.detach' else [source]
                sheet=before_document.get('style_sheet')
                names=({row['name'] for key in ('styles','style_sets','object_defaults') for row in sheet[key]} if sheet is not None else None)
                prepared_content=read_symbol_content(doc,roots,page_proof=True,
                    **({'style_names':names} if names is not None else {}))

        def apply(doc, before_document):
            fonts = font_reports(doc, operations,index=prepared_index)
            progress["phase"] = "native_operations"
            def completed(item, total):
                progress.update(completed=item['index'] + 1, total=total,
                                object_name=item.get('name') or item.get('shape_id') or item['op'])
                journal.set(request_id, 'running', {'progress': dict(progress), 'label': label})

            content_args=({'source_content':prepared_content,'defer_content_proofs':True}
                          if operations[0]['op'].startswith('symbol.') or operations[0]['op']=='shape.step_repeat' else {})
            if prepared_mesh is not None:
                content_args['mesh_plan']=prepared_mesh
            if prepared_style is not None:content_args['style_plan']=prepared_style
            if prepared_master is not None:content_args['master_plan']=prepared_master
            if prepared_paragraph is not None:content_args['paragraph_plan']=prepared_paragraph
            if prepared_page is not None:content_args['page_plan']=prepared_page
            # The complete before snapshot already contains every intrinsic
            # Mesh resource. Reuse it for per-step affine checks without more
            # scratch document exports inside the native command group.
            content_args['mesh_sources']={s['shape_id']:s['mesh'] for s in
                before_document['pages'][session.page_index-1]['shapes'] if 'mesh' in s}
            results = apply_operations_raw(doc, operations, on_operation=completed,index=prepared_index,**content_args)
            progress["phase"] = "after_readback"
            progress["operations"] = results
            return {"operations":results,"font_reports":fonts}

        def verify(doc,before_document,after_document,native_result):
            if prepared_page is not None:
                from core.pages import verify_page_change
                preservation=verify_page_change(before_document,after_document,operations[0],prepared_page)
                page=after_document['pages'][session.page_index-1]
                return {**native_result,'preservation':preservation,
                    'after':{**page,'current_page':session.page_index,'pages':len(after_document['pages']),
                        'page_names':[row.get('name','') for row in after_document['pages']],
                        'response_scope':'document','readback_contract_version':after_document.get('readback_contract_version')}}
            before = {**before_document['pages'][session.page_index-1],
                      'native_unit':before_document['unit'],
                      'reference_point':before_document['reference_point']}
            after=inspect_document_raw(doc,include_shapes=False,curve_detail=False)
            page=after_document['pages'][session.page_index-1]
            after.update(page,shape_count_returned=len(page['shapes']),truncated=False)
            if 'symbol_library' in after_document:
                after['symbol_library']=after_document['symbol_library']
            if 'style_sheet' in after_document:
                after['style_sheet']=after_document['style_sheet']
                after['readback_contract_version']=after_document['readback_contract_version']
            results=native_result['operations']
            from core.symbol_readback import complete_content_proofs
            sheet=after_document.get('style_sheet')
            names=({row['name'] for key in ('styles','style_sets','object_defaults') for row in sheet[key]} if sheet is not None else None)
            complete_content_proofs(doc,operations,results,**({'style_names':names} if names is not None else {}))
            progress["phase"] = "preservation_check"
            # A standalone append changes the page set, rather than existing objects.
            if prepared_style is not None:
                from core.style_object_verification import verify_style_change
                preservation=verify_style_change(doc,before_document,after_document,operations[0],prepared_style)
            elif prepared_master is not None:
                from core.master_conversion_verification import verify_master_conversion
                preservation=verify_master_conversion(doc,before_document,after_document,operations[0],prepared_master)
            elif prepared_paragraph is not None:
                from core.paragraph_formatting import verify_paragraph_change
                preservation=verify_paragraph_change(doc,before_document,after_document,operations[0],prepared_paragraph)
            elif operations[0]["op"] in {"append_page", "page.append", "page.add", "add_page"}:
                appended=after_document
                if len(appended['pages'])!=len(before_document['pages'])+1:
                    raise RuntimeError('READBACK_FAILED: append did not create exactly one page')
                existing={**appended,'pages':appended['pages'][:-1]}
                if existing!=before_document:raise RuntimeError('PRESERVATION_FAILED: append changed existing pages')
                expected=operations[0];canvas=appended['pages'][-1]['canvas']
                if abs(canvas['width']-expected['width_mm'])>0.001 or abs(canvas['height']-expected['height_mm'])>0.001:
                    raise RuntimeError('READBACK_FAILED: appended page dimensions differ')
                preservation = {"page_appended": True,'existing_pages_unchanged':True}
            else:
                # The same final snapshot also protects every unbound page and
                # document-level units, origins, rulers and reference point.
                protected={**after_document}
                if 'symbol_library' in before_document or 'symbol_library' in after_document:
                    from core.symbol_verification import verify_symbol_library
                    verify_symbol_library(before_document,after_document,operations,results)
                    protected['symbol_library']=before_document.get('symbol_library',[])
                from core.layout_verification import verify_other_pages
                verify_other_pages(before_document,protected,session.page_index,operations)
                preservation = check_patch(before, after, operations, results, allowed_changes)
            changed_ids = {item.get('shape_id') for item in results}
            changed_ids.update(sid for item in results for sid in item.get('affected_shape_ids',[]))
            changed_ids.update(sid for item in results for sid in item.get('converted_shape_ids',[]))
            response_after = after if response_scope == 'document' else {
                **{key:value for key,value in after.items() if key != 'shapes'},
                'shapes':[shape for shape in after['shapes'] if shape['shape_id'] in changed_ids],
                'response_scope':'changed', 'total_objects_verified':len(after['shapes'])}
            return {**native_result, "preservation": preservation, "after": response_after}

        def complete(value):
            if prepared_mesh is not None:
                value['result']['mesh_staging_cleanup']=prepared_mesh.cleanup()
            journal.set(request_id, 'committed', value)

        def failed(exc):
            cleanup = prepared_mesh.cleanup() if prepared_mesh is not None else getattr(exc,'mesh_staging_cleanup',None)
            journal.set(request_id,
                'recovery_required' if 'RECOVERY_REQUIRED' in str(exc) else 'rejected_or_rolled_back',
                {'error': str(exc), 'progress': progress, **({'mesh_staging_cleanup':cleanup} if cleanup else {})})

        payload = session_manager.execute(
            session_id,
            apply,
            mutation=True,
            with_before_snapshot=True,
            postflight=verify,
            changes_pages=operations[0]['op'] in {'page.duplicate','page.delete','page.move','page.reorder'},
            expected_revision=expected_revision,
            label=label or "AI edit",
            preflight=preflight,
            preflight_uses_snapshot=True,
            timeout=timeout_seconds,
            on_start=lambda: journal.set(request_id, "running"),
            on_complete=complete,
            on_error=failed,
        )
        result = ToolResult.ok(f"Verified {len(operations)} operation(s)", request_id=request_id, **payload)
        result.warnings = [report for report in payload["result"]["font_reports"] if report.get("requires_native_preview")]
        if record_process is True or (record_process is None and session.display_mode != 'quick'):
            capture = render_preview(session_id, width_px=1440, request_id=request_id, include_vector=True)
            if capture.success:
                result.data['preview'] = get_journal().get(request_id)['result']['preview']
            else:
                result.warnings.append({'process_capture_failed': capture.error,
                                        'native_edit_committed': True, 'do_not_resubmit': True})
        return result
    except Exception as exc:
        if "timed out" in str(exc).lower():
            get_journal().pending(request_id)
            return ToolResult.fail(str(exc), code="OUTCOME_UNKNOWN", retryable=False,
                                   details={"request_id": request_id, "next_tool": "get_operation_status"})
        return _error(exc)


def get_operation_status(request_id: str) -> ToolResult:
    """Read a durable request receipt immediately, even while COM is still busy."""
    try:
        row = get_journal().get(request_id)
        return ToolResult.ok("Request receipt", request_id=request_id, status=row["status"],
                             updated=row["updated"], result=row["result"])
    except Exception as exc:
        return _error(exc)


def set_execution_paused(session_id: str, paused: bool) -> ToolResult:
    """Pause/resume subsequent batches. A currently executing native batch finishes first."""
    try:
        session = session_manager.get(session_id)
        if paused:
            session.paused = True
        else:
            # Human edits made during a pause must be read before resuming.
            session_manager.execute(session_id, lambda doc: None, refresh_fingerprint=True)
            session.paused = False
        return ToolResult.ok("Paused subsequent batches" if paused else "Resumed", **session.public())
    except Exception as exc:
        return _error(exc)


def get_execution_state(session_id: str | None = None, limit: int = 30) -> ToolResult:
    """Read session, progress, checkpoint and receipt metadata without waiting for COM.

    Session fingerprints describe the last confirmed read. Inspect/resume reads
    the actual document before another mutation. Only committed rows are replayable.
    """
    try:
        journal = get_journal()
        all_sessions = session_manager.list_sessions()
        sessions = all_sessions
        if session_id:
            session_manager.get(session_id)
            sessions = [item for item in sessions if item['session_id'] == session_id]
        history = []
        for row in journal.history(session_id, limit):
            payload = row.get('result') or {}
            history.append({'request_id': row['id'], 'status': row['status'],
                'sequence': row.get('sequence'), 'updated': row['updated'],
                'label': row['body'].get('label', row['body'].get('kind', '操作')),
                'operation_count': len(row['body'].get('operations', [])),
                'progress': payload.get('progress'), 'error': payload.get('error'),
                'preview': bool(payload.get('preview')),
                'replayable': row['status'] == 'committed' and bool(payload.get('preview'))})
        return ToolResult.ok('Execution metadata', sessions=sessions, all_sessions=all_sessions,
            recorded_sessions=journal.recorded_sessions(), history=history,
            checkpoints=journal.checkpoints(session_id, session_manager.get(session_id).file_path) if session_id else [],
            native_state='last_confirmed_read', replay_only_committed=True)
    except Exception as exc:
        return _error(exc)


def set_display_mode(session_id: str, mode: Literal['quick', 'objects', 'strokes']) -> ToolResult:
    """Select presentation and future snapshot capture; drawing geometry is unchanged.

    Objects/strokes capture verified native SVG+PNG after each committed batch.
    Stroke presentation follows saved command/object order, never inferred pen motion.
    """
    try:
        if mode not in {'quick', 'objects', 'strokes'}:
            raise ValueError('Unknown display mode')
        session = session_manager.get(session_id)
        session.display_mode = mode
        return ToolResult.ok('Display mode selected', **session.public())
    except Exception as exc:
        return _error(exc)


def export_process_replay(session_id: str, destination_path: str | None = None, overwrite: bool = False) -> ToolResult:
    """Build an offline HTML replay from committed previews, without touching Corel."""
    try:
        from core.replay import build_replay
        if destination_path is None:
            import uuid
            root = Path(os.environ.get('COREL_OUTPUT_ROOT', str(Path(__file__).resolve().parents[2] / 'output')))
            destination_path = str(root / 'process' / ('replay-' + uuid.uuid4().hex + '.html'))
        path = _validated_destination(destination_path, suffixes={".html"}, overwrite=overwrite)
        result = build_replay(get_journal().committed(session_id), path)
        return ToolResult.ok("Exported offline replay", **result)
    except Exception as exc:
        return _error(exc)


def corel_capabilities(include_operation_schema: bool = False) -> ToolResult:
    """Return the installed host, current evidence boundary and typed operation contract."""
    connection = get_connection()
    return ToolResult.ok("Local capabilities", version=connection.status.version,
        instance_id=connection.status.instance_id, constants=SOURCE,
        native_style_reader=getattr(connection,'native_style_reader_status',{'status':'unavailable'}),
        native_wait_budget={'default_seconds':operation_timeout(),'maximum_seconds':1800,
                            'recommended_client_seconds':1830,'environment':'COREL_OPERATION_TIMEOUT_SECONDS',
                            'timeout_cancels_native_write':False},
        operations_schema=BATCH.json_schema() if include_operation_schema else None,
        checkpoint="saved_clean_document_only; native 2019 SaveAsCopy is not association-safe",
        evidence_path=str(Path(__file__).resolve().parents[2] / "evidence"),
        live_features=["open_cdr_by_path", "bound_document_and_page", "typed_native_curves", "local_preservation",
                       "bitmap_import_and_native_trace", "move_top_level_objects_between_layers",
                       "character_format_checked_during_text_edit", "two_shape_boolean_preserving_inputs",
                       "request_deduplication", "durable_status", "batch_pause",
                       "multistop_fountain_fill", "uniform_transparency_and_blends",
                       "outline_dashes_caps_joins_arrows", "native_polygon_flip_skew",
                       "range_font_styles_and_native_format_runs", "native_duplicate_order_alignment",
                       "layer_visibility_editability_printability", "native_powerclip_add_extract",
                       "native_ungroup", "append_page_preserving_bound_origin",
                       "close_saved_bound_document", "pdf_options_readback_and_settings_restore",
                       "native_arc_pie_with_ellipse_frame_readback", "local_node_move_and_type_preservation",
                       "native_contour_creation_parameters_and_generated_geometry",
                       "native_mesh_complete_geometry_color_alpha_readback",
                       "native_mesh_creation_grid_nodes_and_boundary_editing",
                       "native_mesh_affine_placement_and_per_step_parameter_verification",
                       "native_calligraphic_creation_and_editing_with_native_relationship_readback",
                       "bound_all_page_preflight_and_precise_bitmap_density",
                       "all_page_nested_object_query_with_combined_filters_and_pagination",
                       "native_document_local_vector_styles_and_linked_rgb_color_styles",
                       "per_page_master_local_layer_stacking",
                       "native_page_master_layer_ownership_conversion",
                       "native_selected_paragraph_indents_percent_spacing_hyphenation_tab_stops",
                       "native_page_duplicate_delete_move_reorder",
                       "native_table_cell_margins_fill_alignment_and_distribution",
                       "geological_diagram_operation_planning",
                       "native_line_cubic_fillet_chamfer_with_multispan_and_closed_corner_verification"],
        page_lifecycle={'operations':['page.duplicate','page.delete','page.move','page.reorder'],
            'batch':'one page operation per apply_operations request; page ordinals are one-based',
            'copy':'native editable content and layer flags are verified, including hidden or locked local layers',
            'reorder':'order is a permutation of original page ordinals; the bound page remains explicit',
            'delete':'the last page is protected; a surviving replacement may be specified when deleting the bound page'},
        table_formatting={'operations':['table.set_cell_margins','table.set_cell_fill','table.set_cell_alignment',
            'table.distribute_rows','table.distribute_columns'],
            'scope':'native editable tables; one table operation per request, with unselected cells and content protected',
            'units':'margins use millimetres; alignment uses horizontal and vertical names'},
        geology_planning={'tool':'plan_geological_diagram',
            'kinds':['rose','stratigraphic_column','ree','spider','stereonet'],
            'workflow':'prepare a JSON plan, then use apply_operation_file on a bound page and review the saved native CDR',
            'examples':'docs/GEOLOGY.md'},
        style_transactions={'operations':[
            'style.create_from_shape','style.apply','style.set_fill_rgb','style.rename','style.delete',
            'color_style.create','color_style.apply','color_style.set_rgb','color_style.rename','color_style.delete'],
            'scope':'document-local fill/outline styles and vector style sets; RGB linked color styles; complete cross-page/master reference verification',
            'batch':'one style operation per apply_operations request',
            'deletion':'referenced resources require detach_references=true; appearance is preserved',
            'references':'ordinary native vector objects with no fill or uniform fill; inspect first'},
        layer_stacking={'page_master':'Move the bound page master proxy above/below a local or master layer, or front/back among normal layers',
            'reference_scope':'page or page_master for a page_master target; other target scopes retain their own scope'},
        layer_ownership={'operation':'layer.set_master',
            'scope':'Promote a document-unique ordinary page layer to a shared master, or demote the bound page master to that page',
            'batch':'one ownership operation per apply_operations request',
            'content':'ordinary vector, text and groups; complete native geometry and every page projection are verified',
            'preflight':'unlock the source; retain another normal local layer when promoting; rename colliding layers first'},
        paragraph_formatting={'operation':'text.set_paragraph',
            'scope':'unlinked plain, bullet and drop-cap paragraph frames without shape effects, clones or named-style references',
            'range':'one-based paragraph_index and paragraph_count; other paragraphs retain complete formatting',
            'units':'indent and tab positions in mm; spacing_percent supplies line/before/after percentages explicitly',
            'tabs':'replace sorted stops with native alignment and leadered flag; [] clears stops',
            'drop_cap':'change lines, distance_mm and hanging_indent of an existing native drop cap; all selected paragraphs must already have that effect',
            'remove_effect':'remove_effect:true restores selected existing bullet/drop-cap paragraphs to ordinary editable text; submit separately from other paragraph formatting',
            'markers':'native synthetic slots are exposed in paragraph_markers; display_text restores a hidden drop-cap letter and excludes symbol-font bullet codes',
            'batch':'one paragraph operation per request; complete document intent is verified'},
        paragraph_effect_creation={'operation':'text.create_frame','field':'paragraph_effects',
            'scope':'new editable paragraph frames with per-paragraph native bullets or drop caps',
            'bullets':'Wingdings symbol_code108 is the verified filled circle; installed symbol-font glyphs are checked before writing',
            'drop_caps':'one-based paragraph_index, lines, distance_mm and hanging_indent',
            'preservation':'complete text including the hidden first letter, native parameters and the fonts set before effect creation are verified',
            'batch':'create one paragraph-effect frame per request'},
        limits=["CorelDRAW 2019 connector outline edits are rejected before mutation; default bound connectors are supported",
                "unknown native attributes are not fully serialized or verified; unmodeled effects expose type/count only",
                "Mesh resource/node/boundary editing, six direct affine operations and calligraphic create/edit have tested native geometry acceptance; broader source/group/brush combinations remain scoped",
                "Tested Mesh flip Undo and CDR reopen restored complete geometry, with36/50 preview pixels differing by at most2/255; retain raw raster evidence separately",
                "CorelDRAW 2019 corrupts supplementary Unicode through tested creation/insertion/SVG paths; text writes are rejected before mutation. BMP Chinese, Greek and subscript labels remain supported",
                "native bitmap trace creates curves, not editable text or geological interpretation; verify against the source image",
                "Named-style transactions currently reject text, Mesh, clone, generated-effect and symbol-master references before mutation; typography, color harmonies and other paint models need their own native intent verification",
                "moving an object to another layer may change its visual stacking; inspect the preview",
                "visual quality and fonts require task-specific preview review"])


def undo_last_edit(session_id: str) -> ToolResult:
    """Undo the latest CorelDRAW command group in the attached document."""
    try:
        session_manager.undo(session_id)
        session = session_manager.get(session_id)
        return ToolResult.ok("Undid the last CorelDRAW edit", revision=session.revision, session=session.public())
    except Exception as exc:
        return _error(exc, "UNDO_FAILED")


def redo_last_edit(session_id: str) -> ToolResult:
    """Redo the latest undone CorelDRAW command group in the attached document."""
    try:
        payload=session_manager.undo(session_id, redo=True)
        session = session_manager.get(session_id)
        return ToolResult.ok("Redid the last CorelDRAW edit", revision=session.revision, session=session.public(),
                             history=payload.get('result'))
    except Exception as exc:
        return _error(exc, "REDO_FAILED")


def close_bound_document(session_id: str, expected_revision: int) -> ToolResult:
    """Close the exact bound document only when saved and unchanged since inspection.

    Unsaved changes are rejected. Save explicitly first. The document's other
    bound sessions expire too. On timeout, list_open_documents before retrying.
    """
    try:
        return ToolResult.ok('Closed the saved bound CorelDRAW document',
            **session_manager.close(session_id,expected_revision=expected_revision))
    except Exception as exc:return _error(exc,'CLOSE_DOCUMENT_FAILED')


def save_current_document(session_id: str) -> ToolResult:
    """Save to the document's existing path; never performs Save As or invents a filename."""
    try:
        def _save(doc):
            folder = str(getattr(doc, "FilePath", "") or "")
            name = str(getattr(doc, "FileName", "") or "")
            if not folder or not name:
                raise RuntimeError("DOCUMENT_HAS_NO_PATH: use save_document_as for this new document")
            doc.Save()
            return _file_receipt(Path(folder) / name)

        payload = session_manager.execute(session_id, _save, mutation=False)
        return ToolResult.ok("Saved the current CorelDRAW document", **payload)
    except Exception as exc:
        code = "DOCUMENT_HAS_NO_PATH" if "DOCUMENT_HAS_NO_PATH" in str(exc) else "SAVE_FAILED"
        return _error(exc, code)


def save_document_as(session_id: str, destination_path: str, overwrite: bool = False) -> ToolResult:
    """Explicitly save the attached document to a new absolute .cdr path."""
    try:
        path = _validated_destination(
            destination_path,
            suffixes={".cdr"},
            overwrite=overwrite,
        )

        def _save_as(doc):
            for opened in doc.Application.Documents:
                if str(opened.FullFileName) and Path(str(opened.FullFileName)).resolve() == path and opened._oleobj_ != doc._oleobj_:
                    raise RuntimeError("Save As destination is already open in a different native document")
            path.parent.mkdir(parents=True, exist_ok=True)
            options = doc.Application.CreateStructSaveAsOptions()
            options.Overwrite = overwrite
            doc.SaveAs(str(path), options)
            return _file_receipt(path)

        payload = session_manager.execute(session_id, _save_as, mutation=False)
        session = session_manager.get(session_id)
        session.file_path = os.path.normcase(os.path.abspath(str(path)))
        session.document_name = path.name
        payload["session"] = session.public()
        return ToolResult.ok("Saved the CorelDRAW document to a new path", **payload)
    except Exception as exc:
        return _error(exc, "SAVE_AS_FAILED")


def _file_receipt(path):
    path = Path(path)
    if not path.is_file() or path.stat().st_size == 0:
        raise RuntimeError(f"Expected a nonempty saved file: {path}")
    return {"path": str(path), "bytes": path.stat().st_size,
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


def save_document_copy(session_id: str, destination_path: str | None = None, overwrite: bool = False) -> ToolResult:
    """Checkpoint a saved, clean CDR without changing its association; reopen and verify.

    Corel 2019 SaveAsCopy retargets the source. For this host, copy the saved
    native bytes instead. Dirty/unsaved documents fail before any write: call
    save_current_document/save_document_as explicitly first.
    """
    phase = {'phase': 'validate_destination'}
    try:
        if destination_path is None:
            import uuid
            root = Path(os.environ.get('COREL_OUTPUT_ROOT', str(Path(__file__).resolve().parents[2] / 'output')))
            destination_path = str(root / 'checkpoints' / (uuid.uuid4().hex + '.cdr'))
        path = _validated_destination(destination_path, suffixes={".cdr"}, overwrite=overwrite)

        def save(doc):
            phase['phase'] = 'source_readback'
            association = (str(doc.FilePath), str(doc.FileName))
            source = Path(str(doc.FullFileName))
            if bool(doc.Dirty) or not source.is_file():
                raise RuntimeError("CHECKPOINT_REQUIRES_SAVE: save the current native document explicitly first")
            if source.resolve() == path:
                raise ValueError("Checkpoint destination must differ from the associated source")
            for opened in doc.Application.Documents:
                if str(opened.FullFileName) and Path(str(opened.FullFileName)).resolve() == path:
                    raise RuntimeError("Checkpoint destination is open in CorelDRAW")
            path.parent.mkdir(parents=True, exist_ok=True)
            before = semantic_document(doc)
            phase['phase'] = 'copy_saved_bytes'
            original_hash = _file_receipt(source)["sha256"]
            descriptor, temporary = tempfile.mkstemp(prefix=".checkpoint-", suffix=".cdr", dir=path.parent)
            os.close(descriptor)
            temporary = Path(temporary)
            try:
                shutil.copyfile(source, temporary)
                if _file_receipt(temporary)["sha256"] != original_hash or _file_receipt(source)["sha256"] != original_hash:
                    raise RuntimeError("Source changed while creating the checkpoint")
                if path.exists() and not overwrite:
                    raise FileExistsError(path)
                if overwrite:
                    os.replace(temporary, path)
                else:
                    # Windows rename refuses an existing destination.
                    os.rename(temporary, path)
            finally:
                temporary.unlink(missing_ok=True)
            phase['phase'] = 'open_checkpoint'
            reopened = doc.Application.OpenDocument(str(path))
            try:
                phase['phase'] = 'checkpoint_readback'
                delta = differences(reopened_content(before), reopened_content(semantic_document(reopened)))
                if delta:
                    raise RuntimeError(f"Checkpoint native reopen differs from source: {delta}")
            finally:
                phase['phase'] = 'close_checkpoint'
                reopened.Activate()
                reopened.Close()
                doc.Activate()
            phase['phase'] = 'verify_association'
            if association != (str(doc.FilePath), str(doc.FileName)):
                raise RuntimeError(f"SaveAsCopy association changed: {association!r} -> {(str(doc.FilePath), str(doc.FileName))!r}")
            return {**_file_receipt(path), "association_preserved": True,
                    "native_reopen_verified": True, "method": "verified_saved_native_bytes",
                    'source_path': str(source),
                    'content_fingerprint': _state_fingerprint(reopened_content(before))}

        payload = session_manager.execute(session_id, save)
        # Retain an immutable, content-addressed copy even when the caller later
        # overwrites its convenience path. A byte-identical copy shares reopen proof.
        receipt = payload['result']
        root = Path(os.environ.get('COREL_OUTPUT_ROOT', str(Path(__file__).resolve().parents[2] / 'output')))
        stored = root / 'checkpoints' / (receipt['sha256'] + '.cdr')
        stored.parent.mkdir(parents=True, exist_ok=True)
        if not stored.exists():
            with Path(receipt['path']).open('rb') as original, stored.open('xb') as target:
                shutil.copyfileobj(original, target)
        if _file_receipt(stored)['sha256'] != receipt['sha256']:
            raise RuntimeError('Immutable checkpoint storage differs from its native verification')
        checkpoint = get_journal().add_checkpoint(session_id,
            {**receipt, 'requested_path': receipt['path'], 'path': str(stored)})
        payload['result']['checkpoint_id'] = checkpoint['checkpoint_id']
        return ToolResult.ok("Saved a checkpoint copy", **payload)
    except Exception as exc:
        result = _error(exc, 'SAVE_COPY_FAILED')
        result.details = phase
        return result


def restore_checkpoint(session_id: str, checkpoint_id: str, request_id: str) -> ToolResult:
    """Open a verified checkpoint as a NEW bound working copy, retaining the source.

    Original documents, including unsaved human edits, are never overwritten or
    closed. Keep request_id stable; an unknown outcome must be queried before retry.
    """
    try:
        journal = get_journal()
        checkpoint = journal.checkpoint(checkpoint_id, session_id, session_manager.get(session_id).file_path)['receipt']
        body = {'session_id': session_id, 'kind': 'restore_checkpoint',
                'checkpoint_id': checkpoint_id, 'label': '恢复检查点到新工作副本'}
        row, fresh = journal.claim(request_id, body)
        if not fresh:
            if row['status'] == 'committed':
                return ToolResult.ok('Checkpoint already restored', deduplicated=True, **row['result'])
            return ToolResult.fail('Restore is already recorded; query get_operation_status',
                code='REQUEST_ALREADY_RECORDED', details={'request_id': request_id, 'status': row['status']})

        def restore(doc, before):
            source = Path(checkpoint['path'])
            if _file_receipt(source)['sha256'] != checkpoint['sha256']:
                raise RuntimeError('CHECKPOINT_CHANGED: checkpoint bytes no longer match its verified receipt')
            root = Path(os.environ.get('COREL_OUTPUT_ROOT', str(Path(__file__).resolve().parents[2] / 'output')))
            path = root / 'recovery' / ('restored-' + hashlib.sha256(request_id.encode()).hexdigest()[:24] + '.cdr')
            path = _validated_destination(str(path.resolve()), suffixes={'.cdr'}, overwrite=False)
            path.parent.mkdir(parents=True, exist_ok=True)
            with source.open('rb') as original, path.open('xb') as target:
                shutil.copyfileobj(original, target)
            if _file_receipt(path)['sha256'] != checkpoint['sha256']:
                raise RuntimeError('Restored copy bytes differ from the selected checkpoint')
            restored = doc.Application.OpenDocument(str(path))
            doc.Activate()
            observed = semantic_document(restored)
            if _state_fingerprint(reopened_content(observed)) != checkpoint['content_fingerprint']:
                raise RuntimeError('CHECKPOINT_NATIVE_MISMATCH: original is retained; inspect the new working copy')
            if differences(before, semantic_document(doc)):
                raise RuntimeError('SOURCE_CHANGED_DURING_RESTORE: inspect source; it has not been overwritten')
            metadata = session_manager._metadata(restored, int(doc.Application.Documents.Count))
            session = session_manager._register(metadata, 'duplicate_then_edit')
            restored.Activate()
            return {**_file_receipt(path), 'new_session': session.public(),
                    'original_retained': True, 'native_reopen_verified': True,
                    'source_unchanged': True, 'checkpoint_id': checkpoint_id}

        payload = session_manager.execute(session_id, restore, with_before_snapshot=True,
            on_start=lambda: journal.set(request_id, 'running'),
            on_complete=lambda value: journal.set(request_id, 'committed', value),
            on_error=lambda exc: journal.set(request_id, 'rejected_or_rolled_back', {'error': str(exc)}))
        return ToolResult.ok('Restored selected checkpoint to a new working copy', **payload)
    except Exception as exc:
        if 'timed out' in str(exc).lower():
            get_journal().pending(request_id)
            return ToolResult.fail(str(exc), code='OUTCOME_UNKNOWN', retryable=False,
                                   details={'request_id': request_id, 'next_tool': 'get_operation_status'})
        return _error(exc, 'RESTORE_FAILED')


def bind_document_page(session_id: str, page_index: int) -> ToolResult:
    """Explicitly bind a session to a page; switching the UI alone never retargets edits."""
    try:
        return ToolResult.ok("Bound target page", **session_manager.bind_page(session_id, page_index))
    except Exception as exc:
        return _error(exc)


def render_preview(
    session_id: str,
    destination_path: str | None = None,
    width_px: int = 800,
    overwrite: bool = False,
    request_id: str | None = None,
    include_vector: bool = False,
) -> ToolResult:
    """Render the attached document page to a PNG without saving or changing the CDR file."""
    try:
        if destination_path is None:
            root = Path(os.environ.get('COREL_OUTPUT_ROOT', str(Path(__file__).resolve().parents[2] / 'output')))
            import uuid
            destination_path = str(root / 'process' / (uuid.uuid4().hex + '.png'))
        path = _validated_destination(
            destination_path,
            suffixes={".png"},
            overwrite=overwrite,
        )

        def _preview(doc):
            result = export_tools.export_preview_png(str(path), width_px=width_px)
            if not result.success:
                raise RuntimeError(result.error or "Preview export failed")
            receipt = _file_receipt(path)
            if include_vector:
                vector_path = path.with_suffix('.svg')
                if vector_path.exists() and not overwrite:
                    raise FileExistsError(vector_path)
                vector = export_tools.export_svg(str(vector_path))
                if not vector.success:
                    raise RuntimeError(vector.error or 'Native vector snapshot failed')
                receipt['vector'] = _file_receipt(vector_path)
                receipt['vector']['provenance'] = 'native_export_after_confirmed_batch'
            return {**(result.data or {}), **receipt}

        payload = session_manager.execute(
            session_id,
            _preview,
            mutation=False,
            timeout=None,
        )
        if payload["verification"]["before"] != payload["verification"]["after"]:
            raise RuntimeError("PREVIEW_CHANGED_NATIVE_STATE: inspect the document before continuing")
        if request_id:
            get_journal().attach_preview(request_id, payload["verification"]["after"], payload['result'])
        return ToolResult.ok("Rendered a preview of the live document", **payload)
    except Exception as exc:
        return _error(exc, "PREVIEW_FAILED")


def view_document(session_id: str, width_px: int = 1000, region_mm: dict[str, float] | None = None):
    """Return a bound page as MCP PNG content plus readback metadata; no CDR save.

    Adapted from Anhfurev/coreldraw-mcp's Apache-2.0 inline-image approach.
    Target binding, export and unchanged-state verification use this bridge.
    """
    import base64
    from mcp.types import ImageContent, TextContent

    if not 256 <= width_px <= 2400:
        raise ValueError("width_px must be between 256 and 2400")

    def capture(doc,before):
        output = Path(os.environ.get("COREL_OUTPUT_ROOT", str(Path(__file__).resolve().parents[2] / "output")))
        output.mkdir(parents=True, exist_ok=True)
        descriptor, filename = tempfile.mkstemp(prefix=".view-", suffix=".png", dir=output)
        os.close(descriptor)
        path = Path(filename)
        try:
            result = export_tools.export_preview_png(str(path), width_px=width_px, region_mm=region_mm)
            if not result.success:
                raise RuntimeError(result.error or "Native preview export failed")
            data = path.read_bytes()
            if not data.startswith(b"\x89PNG\r\n\x1a\n"):
                raise RuntimeError("Native preview is not a PNG")
            return {"image_bytes": data, "image_sha256": hashlib.sha256(data).hexdigest(),
                    "dimensions": {key: value for key, value in (result.data or {}).items()
                                   if key in {"actual_width_px", "actual_height_px", "dpi", "region_mm"}}}
        finally:
            path.unlink(missing_ok=True)

    def verify_unchanged(doc,before,after,result):
        import json
        from core.verification import differences
        changed=differences(before,after)
        if changed:
            raise RuntimeError('PREVIEW_CHANGED_NATIVE_STATE: '+json.dumps(changed,ensure_ascii=False))
        return result
    payload = session_manager.execute(session_id, capture, mutation=False,
        with_before_snapshot=True,postflight=verify_unchanged)
    data = payload["result"].pop("image_bytes")
    metadata = ToolResult.ok("Verified bound page preview", **payload)
    return [TextContent(type="text", text=metadata.model_dump_json()),
            ImageContent(type="image", data=base64.b64encode(data).decode("ascii"), mimeType="image/png")]


def export_document(
    session_id: str,
    format: str,
    destination_path: str,
    dpi: int = 300,
    overwrite: bool = False,
    pdf_options: PDFOptions | None = None,
) -> ToolResult:
    """Export the attached document as pdf, dxf, svg, png, or jpeg without changing its CDR path."""
    try:
        fmt = format.strip().lower()
        allowed = {"pdf", "dxf", "svg", "png", "jpeg", "jpg"}
        if fmt not in allowed:
            raise ValueError(f"Unsupported export format: {fmt}")
        if pdf_options is not None and fmt!='pdf':raise ValueError('pdf_options requires PDF output')
        validated_pdf=PDFOptions.model_validate(pdf_options or {}).model_dump()
        expected_suffix = ".jpg" if fmt == "jpg" else f".{fmt}"
        accepted_suffixes = {expected_suffix}
        if fmt in {"jpeg", "jpg"}:
            accepted_suffixes = {".jpg", ".jpeg"}
        path = _validated_destination(
            destination_path,
            suffixes=accepted_suffixes,
            overwrite=overwrite,
        )

        def _export(doc):
            if fmt == "pdf":
                return export_tools.export_pdf_document(doc,str(path),**validated_pdf)
            elif fmt == "dxf":
                result = export_tools.export_dxf(str(path))
            elif fmt == "svg":
                result = export_tools.export_svg(str(path))
            elif fmt == "png":
                result = export_tools.export_png(str(path), dpi=dpi)
            else:
                result = export_tools.export_jpeg(str(path), dpi=dpi)
            if not result.success:
                raise RuntimeError(result.error or f"{fmt} export failed")
            return result.data or {"path": str(path), "format": fmt}

        payload = session_manager.execute(
            session_id,
            _export,
            mutation=False,
            timeout=None,
        )
        if payload["verification"]["before"] != payload["verification"]["after"]:
            raise RuntimeError("EXPORT_CHANGED_NATIVE_STATE: inspect the document before continuing")
        return ToolResult.ok(f"Exported the live document as {fmt}", **payload)
    except Exception as exc:
        return _error(exc, "EXPORT_FAILED")


def detach_document(session_id: str) -> ToolResult:
    """End an MCP document session without closing or saving the CorelDRAW document."""
    try:
        session_manager.get(session_id)
        session_manager.detach(session_id)
        return ToolResult.ok("Detached the live-edit session; CorelDRAW remains open")
    except Exception as exc:
        return _error(exc, "SESSION_NOT_FOUND")
