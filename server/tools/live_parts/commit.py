# Modified for the CorelDRAW 2019 local fork; see CHANGELOG.md.
"""Execute a prepared edit, verify its complete readback and persist its receipt."""
from __future__ import annotations

import time
from typing import Any, Literal

from core.contracts import Operation
from core.operations import apply_operations_raw
from core.mesh_placement import MESH_AFFINE_OPS
from core.verification import check_patch

from .common import ToolResult, _Request, get_journal, operation_timeout, session_manager
from .prepare import PreparedEdit, _ReviewedSlice, compile_batch, inspect_document_raw
from .render import render_preview


class _Edit(PreparedEdit):
    def __init__(self, session, page_id, generation, compiled, journal, request_id, label, response_scope):
        super().__init__(session, page_id, generation, compiled)
        self.journal = journal
        self.request_id = request_id
        self.label = label
        self.response_scope = response_scope
        self.last_report = 0.0

    def completed(self, item, total):
        progress = self.progress
        progress.update(completed=item['index'] + 1, total=total,
                        object_name=item.get('name') or item.get('shape_id') or item['op'])
        # Keep exact in-memory progress for failures. Persist first,
        # final and periodic progress even for slow individual calls.
        done = progress["completed"]
        now = time.monotonic()
        if done not in (1, total) and done % 16 and now - self.last_report < 0.1:
            return
        self.journal.set(self.request_id, 'running', {'progress': dict(progress), 'label': self.label})
        self.last_report = now

    def apply(self, doc, before_document):
        compiled, session = self.compiled, self.session
        operations = compiled.operations
        self.progress["phase"] = "native_operations"
        content_args=({'source_content':self.content,'defer_content_proofs':True}
                      if operations[0]['op'].startswith('symbol.') or operations[0]['op']=='shape.step_repeat' else {})
        if self.mesh is not None:
            content_args['mesh_plan']=self.mesh
        if self.style is not None:content_args['style_plan']=self.style
        if self.master is not None:content_args['master_plan']=self.master
        if self.paragraph is not None:content_args['paragraph_plan']=self.paragraph
        if self.page is not None:content_args['page_plan']=self.page
        # The complete before snapshot already contains every intrinsic
        # Mesh resource. Reuse it for per-step affine checks without more
        # scratch document exports inside the native command group.
        if any(item.op in MESH_AFFINE_OPS for item in compiled.compiled_ops):
            content_args['mesh_sources']={s['shape_id']:s['mesh'] for s in
                before_document['pages'][session.page_index-1]['shapes'] if 'mesh' in s}
        bound_page = session_manager._resolve_page(session, doc) if len(operations) > 1 else None

        def step_completed(item, total):
            self.completed(item, total)
            if item["index"] + 1 < total:
                # Setters may pump host events. Recheck collection membership
                # before allowing the next operation to use a prepared handle.
                session_manager._verify_binding(session, doc, bound_page)

        results = apply_operations_raw(doc, operations, on_operation=step_completed, index=self.index,
                                       prepared=True, compiled=compiled, **content_args)
        self.progress["phase"] = "after_readback"
        self.progress["operations"] = results
        return {"operations":results,"font_reports":self.fonts}

    def verify(self, doc, before_document, after_document, native_result):
        session, operations = self.session, self.compiled.operations
        allowed_changes = self.compiled.allowed_changes
        if self.page is not None:
            from core.pages import verify_page_change
            preservation=verify_page_change(before_document,after_document,operations[0],self.page)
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
        self.progress["phase"] = "preservation_check"
        # A standalone append changes the page set, rather than existing objects.
        if self.style is not None:
            from core.style_object_verification import verify_style_change
            preservation=verify_style_change(doc,before_document,after_document,operations[0],self.style)
        elif self.master is not None:
            from core.master_conversion_verification import verify_master_conversion
            preservation=verify_master_conversion(doc,before_document,after_document,operations[0],self.master)
        elif self.paragraph is not None:
            from core.paragraph_formatting import verify_paragraph_change
            preservation=verify_paragraph_change(doc,before_document,after_document,operations[0],self.paragraph)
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
        response_after = after if self.response_scope == 'document' else {
            **{key:value for key,value in after.items() if key != 'shapes'},
            'shapes':[shape for shape in after['shapes'] if shape['shape_id'] in changed_ids],
            'response_scope':'changed', 'total_objects_verified':len(after['shapes'])}
        return {**native_result, "preservation": preservation, "after": response_after}

    def complete(self, value):
        if self.mesh is not None:
            value['result']['mesh_staging_cleanup']=self.mesh.cleanup()
        self.journal.set(self.request_id, 'committed', value)

    def failed(self, exc):
        if "BeginCommandGroup" in str(exc):
            self.progress["stage"] = "BeginCommandGroup"
        cleanup = self.mesh.cleanup() if self.mesh is not None else getattr(exc,'mesh_staging_cleanup',None)
        self.journal.set(self.request_id,
            'recovery_required' if 'RECOVERY_REQUIRED' in str(exc) else 'rejected_or_rolled_back',
            {'error': str(exc), 'progress': self.progress, **({'mesh_staging_cleanup':cleanup} if cleanup else {})})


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
    request = _Request(request_id)
    try:
        session = session_manager.get(session_id)
        frozen_page_id = page_id or session.page_id
        generation = getattr(session, "binding_generation", 0)
        timeout_seconds=operation_timeout(timeout_seconds)
        compiled = compile_batch(operations.batch if isinstance(operations, _ReviewedSlice) else operations,
                                 allowed_changes=allowed_changes)
        operations = compiled.operations
        allowed_changes = compiled.allowed_changes
        body = {"session_id": session_id, "page_id": frozen_page_id,
                "expected_revision": expected_revision, "label": label,
                "operations": operations, "allowed_changes": allowed_changes}
        journal = get_journal()
        row, fresh = request.claim(journal, body)
        if not fresh:
            if row["status"] == "committed":
                return ToolResult.ok("Request already committed; no second write", request_id=request_id,
                                     deduplicated=True, **row["result"])
            return ToolResult.fail(f"Request has status {row['status']}; inspect its receipt before continuing",
                                   code="REQUEST_ALREADY_RECORDED", details={"request_id": request_id, "status": row["status"]})

        edit = _Edit(session, frozen_page_id, generation, compiled, journal, request_id, label, response_scope)
        payload = request.execute(
            session_id,
            edit.apply,
            mutation=True,
            frozen_page_id=frozen_page_id,
            binding_generation=generation,
            with_before_snapshot=True,
            postflight=edit.verify,
            changes_pages=operations[0]['op'] in {'page.duplicate','page.delete','page.move','page.reorder'},
            expected_revision=expected_revision,
            label=label or "AI edit",
            preflight=edit.preflight,
            preflight_uses_snapshot=True,
            timeout=timeout_seconds,
            on_start=lambda: journal.set(request_id, "running"),
            on_complete=edit.complete,
            on_error=edit.failed,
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
        session_manager.invalidate_snapshot(session_id)
        return request.error(exc)
    finally:
        request.close()
