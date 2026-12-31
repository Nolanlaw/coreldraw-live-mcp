"""Bound snapshots, preflight and output verification."""
from contextlib import closing
from pathlib import Path
import shutil
import uuid
from tempfile import TemporaryDirectory
from core.contract_base import normalize_paragraphs
from core.ops.index import ShapeIndex
from core.operations import prepare_operations
from tools import live
from tools.merge_sources import _sha, _content, _need
from tools.merge_store import _MergeCheckpointStore, _checkpoint


def _snapshot(sid,timeout,contract_version=None):
    if contract_version in (1,2,3):
        from core.sessions import semantic_document
        return live.session_manager.execute(sid,
            lambda doc:semantic_document(doc,reader_contract_version=3 if contract_version==3 else 2),
            refresh_fingerprint=True,timeout=timeout)['result']
    return live.session_manager.execute(sid,lambda doc,before:before,
        with_before_snapshot=True,refresh_fingerprint=True,timeout=timeout)['result']


def _close(sid):
    session=live.session_manager.get(sid)
    _need(live.close_bound_document(sid,session.revision))


def _preflight(sid,plan,timeout):
    def check(doc,before):
        original=doc.ActivePage;indices={}
        try:
            for record in plan['records']:
                for item in record['pages']:
                    number=item['page_index']
                    if not 1<=number<=int(doc.Pages.Count):raise ValueError(f'Template has no page {number}')
                    page=doc.Pages.Item(number);page.Activate()
                    if number not in indices:indices[number]=ShapeIndex(page)
                    prepare_operations(doc,item['operations'],index=indices[number])
            return before
        finally:original.Activate()
    return live.session_manager.execute(sid,check,with_before_snapshot=True,
        refresh_fingerprint=True,timeout=timeout)['result']


def _verify_values(state,record):
    for page in record['pages']:
        shapes=state['pages'][page['page_index']-1]['shapes']
        for op in page['operations']:
            matches=[s for s in shapes if s['name']==op['target']]
            if len(matches)==1 and matches[0].get('text_overflow') is True:
                raise RuntimeError(f"DATA_MERGE_TEXT_OVERFLOW: page {page['page_index']} / {op['target']}")
            if (len(matches)!=1 or matches[0]['native_type']!=6
                    or not matches[0].get('editable_text') or matches[0].get('text')!=normalize_paragraphs(op['value'])):
                raise RuntimeError(f"DATA_MERGE_READBACK_FAILED: page {page['page_index']} / {op['target']}")


def _inspect_output(path,expected,record,timeout):
    version=record.get('verification_readback_contract_version',1)
    opened=_need(live.open_existing_document(str(path)));sid=opened['session_id']
    opened_new = bool(opened.get("opened_new"))
    try:
        # v21 reopens on page1. DrawingOrigin is relative to the active page;
        # preserve its protection by comparing in the same explicit page frame
        # used for the pre-save snapshot, including differently sized pages.
        verification_page=record['pages'][-1]['page_index']
        _need(live.bind_document_page(sid,verification_page))
        state=_snapshot(sid,timeout,contract_version=version)
        if _content(state,version)!=expected:
            if not opened_new:
                raise RuntimeError('DATA_MERGE_OUTPUT_CHANGED: open output differs from the recorded content')
            raise RuntimeError('DATA_MERGE_REOPEN_FAILED: complete CDR content differs')
        _verify_values(state,record)
        return opened_new
    finally:
        if opened_new:
            _close(sid)
        else:
            live.detach_document(sid)


def _verify_file(path,expected,record,timeout):
    if _inspect_output(path,expected,record,timeout):
        return _sha(path)
    # A matching in-memory document proves neither ownership nor the saved bytes.
    # Reopen an isolated copy for disk verification without saving or closing the original.
    path = Path(path)
    with TemporaryDirectory(dir=path.parent, prefix='.merge-check-') as directory:
        copy = Path(directory) / path.name
        shutil.copyfile(path, copy)
        digest = _sha(copy)
        if not _inspect_output(copy,expected,record,timeout) or _sha(path) != digest:
            raise RuntimeError('DATA_MERGE_OUTPUT_CHANGED: cannot confirm saved output')
        return digest


def _track_copy(manifest, manifest_path, row, working, state, digest):
    store = manifest["records"]
    if isinstance(store, _MergeCheckpointStore):
        store.track_copy(row, working, state, digest)
    else:
        row.update(working_copy=str(working), working_sha256=digest, working_state=state)
        _checkpoint(manifest_path, manifest, row)


def _owned_copy(store, row, workdir, state):
    if not row.get("working_copy") or row.get("session_id"):
        return None
    path = Path(row["working_copy"])
    if (path.parent != workdir or not path.is_file() or path.is_symlink()
            or workdir.resolve() != workdir or not store.owns_copy(row, path, state)):
        return None
    return path if _sha(path) == row["working_sha256"] else None


def _working_file(template, template_hash, record, row, manifest, manifest_path, workdir):
    if row.get("working_copy"):
        working = _owned_copy(manifest["records"], row, workdir, "prepared")
        if not working or row["working_sha256"] != template_hash:
            raise RuntimeError("DATA_MERGE_RECOVERY_REQUIRED: check the recorded template copy before retrying")
        return working
    if workdir.resolve() != workdir:
        raise RuntimeError("DATA_MERGE_RECOVERY_REQUIRED: working directory is redirected")
    working=workdir/f"{record['row_number']:06d}-{uuid.uuid4().hex[:8]}.cdr"
    with template.open('rb') as source,working.open('xb') as target:shutil.copyfileobj(source,target)
    if _sha(working)!=template_hash:raise RuntimeError('DATA_MERGE_SOURCE_CHANGED: template changed while copying')
    _track_copy(manifest, manifest_path, row, working, "prepared", template_hash)
    return working


def _open_owned(working):
    opened = _need(live.open_existing_document(str(working)))
    if not opened.get('opened_new'):
        live.detach_document(opened['session_id'])
        raise RuntimeError('DATA_MERGE_RECOVERY_REQUIRED: working copy is already open')
    return opened['session_id']


def _edit_record(sid, record, row, manifest, manifest_path, timeout, preflight):
    ids = {str(p['page_index']): f"merge-{manifest['request_id']}-r{record['row_number']}-p{p['page_index']}"
           for p in record['pages']}
    row.update(session_id=sid, status='editing', page_request_ids=ids, working_state="open")
    _checkpoint(manifest_path, manifest, row)
    if preflight:_preflight(sid,preflight,timeout)
    for page in record['pages']:
        _need(live.bind_document_page(sid,page['page_index']))
        revision=live.session_manager.get(sid).revision
        _need(live.apply_operations(sid,revision,'CSV record '+str(record['row_number']),page['operations'],
            ids[str(page['page_index'])],record_process=False,timeout_seconds=timeout,response_scope='changed'))
    final=_snapshot(sid,timeout);_verify_values(final,record)
    row.update(status='ready_to_save',expected_content_sha256=_content(final),
        readback_contract_version=final.get('readback_contract_version',1),
        verification_page_index=record['pages'][-1]['page_index']);_checkpoint(manifest_path, manifest, row)


def _preserve_failure(sid, working, row, manifest, manifest_path):
    if live.session_manager.get(sid).recovery_required:
        return
    # Only the new session on the private copy can enter this branch.
    _need(live.save_current_document(sid))
    _close(sid)
    row['session_id'] = None
    _track_copy(manifest, manifest_path, row, working, "edited", _sha(working))


def _record(template,template_hash,path,record,row,manifest,manifest_path,workdir,timeout,preflight):
    working = _working_file(template, template_hash, record, row, manifest, manifest_path, workdir)
    sid = _open_owned(working)
    try:
        _edit_record(sid, record, row, manifest, manifest_path, timeout, preflight)
        _need(live.save_document_as(sid,str(path),overwrite=False))
    except BaseException:
        _preserve_failure(sid, working, row, manifest, manifest_path)
        raise
    _close(sid)
    row['session_id'] = None
    # A successful Save As normally leaves the original template copy intact.
    # Never adopt a different file that happened to replace it while open.
    row['working_state'] = "prepared"
    store = manifest["records"]
    if isinstance(store, _MergeCheckpointStore) and _owned_copy(store, row, workdir, "prepared"):
        _track_copy(manifest, manifest_path, row, working, "closed", template_hash)
    else:
        row["working_state"] = "retained"
        _checkpoint(manifest_path, manifest, row)
    proof={**record,'verification_readback_contract_version':row['readback_contract_version']}
    digest=_verify_file(path,row['expected_content_sha256'],proof,timeout)
    row.update(status='verified',sha256=digest);_checkpoint(manifest_path, manifest, row)


def _publish_copy(working, path, row, record, store, timeout):
    """Reopen only the owned edited CDR. Prove the story and whole document before Save As."""
    try:
        sid = _open_owned(working)
        try:
            row.update(session_id=sid)
            store.save(row)
            version = row.get("readback_contract_version", 1)
            _need(live.bind_document_page(sid, record['pages'][-1]['page_index']))
            state = _snapshot(sid, timeout, contract_version=version)
            if _content(state, version) != row["expected_content_sha256"]:
                raise RuntimeError("edited content differs")
            _verify_values(state, record)
            _need(live.save_document_as(sid, str(path), overwrite=False))
        finally:
            _close(sid)
            row.update(session_id=None)
            store.save(row)
    except Exception as exc:
        raise RuntimeError(f"DATA_MERGE_RECOVERY_REQUIRED: inspect {working} before retrying: {exc}") from exc


def _reconcile(path, row, record, store, workdir, timeout):
    expected = row.get("expected_content_sha256")
    if not path.exists():
        working = _owned_copy(store, row, workdir, "edited")
        if not working or not expected:
            raise RuntimeError("DATA_MERGE_RECOVERY_REQUIRED: restore the verified edited working copy "
                               "or reconcile its native session before retrying")
        _publish_copy(working, path, row, record, store, timeout)
    elif not expected:
        raise FileExistsError("DATA_MERGE_OUTPUT_EXISTS: " + str(path))
    proof = {**record, "verification_readback_contract_version": row.get("readback_contract_version", 1)}
    digest = _verify_file(path, expected, proof, timeout)
    row.update(sha256=digest, status="verified", session_id=None)
    store.save(row)


def _release_copy(store, row, workdir, template_hash):
    """Release only registered, closed copies after successful destination verification."""
    state = row.get("working_state")
    if row["status"] != "verified" or state not in ("closed", "edited"):
        return
    working = _owned_copy(store, row, workdir, state)
    if working is None:
        return
    if state == "closed" and row["working_sha256"] == template_hash:
        working.unlink()
        row.update(working_copy=None, working_state="released")
    elif state == "edited":
        # Keep the failed variant as evidence even if the final native save was byte-identical.
        archive = workdir.with_name(workdir.name.removesuffix("-work") + "-recovery")
        archive.mkdir(exist_ok=True)
        if archive.resolve() != archive:
            raise RuntimeError("DATA_MERGE_RECOVERY_REQUIRED: recovery directory is redirected")
        target = archive / working.name
        if target.exists():
            raise FileExistsError("DATA_MERGE_RECOVERY_REQUIRED: " + str(target))
        working.rename(target)
        row.update(recovery_copy=str(target), working_copy=None, working_state="retained")
    store.save(row)
