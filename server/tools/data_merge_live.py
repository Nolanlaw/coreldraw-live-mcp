"""CSV variants through the existing bound-document transaction and CDR checks."""
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import re
import shutil
import uuid

from core.data_merge import plan_csv_merge
from core.contract_base import normalize_paragraphs
from core.models import ToolResult
from core.operations import ShapeIndex, prepare_operations
from core.verification import reopened_content
from core.named_style_readback import canonical_color_references
from tools import live


def _sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream,'sha256').hexdigest()


def _digest(value):
    return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,
        separators=(',',':')).encode('utf8')).hexdigest()


def _content(state,contract_version=None):
    version=state.get('readback_contract_version',1) if contract_version is None else contract_version
    if type(version) is not int or version not in (1,2,3,4):
        raise ValueError('Unsupported merge readback contract version')
    actual=state.get('readback_contract_version',1)
    if actual in (3,4) and not isinstance(state.get('style_sheet'),dict):
        raise RuntimeError('DATA_MERGE_READBACK_CONTRACT_MISMATCH: missing stylesheet coverage')
    if version in (3,4):
        if actual!=version:raise RuntimeError('DATA_MERGE_READBACK_CONTRACT_MISMATCH')
        return _digest(canonical_color_references(reopened_content(state)))
    if version==2 and actual not in (2,3,4):
        raise RuntimeError('DATA_MERGE_READBACK_CONTRACT_MISMATCH')
    if actual in (3,4) and any(ref['path']==[] for page in [*state['pages'],*([state['master_page']] if state.get('master_page') else [])]
                        for shape in page['shapes'] for ref in shape.get('style_links',[])):
        raise RuntimeError('DATA_MERGE_READBACK_CONTRACT_MISMATCH: legacy style-set checkpoints require the native legacy reader')
    # Persisted v1/v2 checkpoints retain their original exact hash contract.
    # Project only the new style coverage away; no document or record is rewritten.
    def shapes(rows):
        return [{k:v for k,v in shape.items() if k!='style_links'} for shape in rows]
    def page(row):
        return {**{k:v for k,v in row.items() if k!='all_layers'},'shapes':shapes(row.get('shapes',[]))}
    state={k:v for k,v in state.items() if k!='style_sheet'}
    state['pages']=[page(row) for row in state['pages']]
    if state.get('master_page') is not None:state['master_page']=page(state['master_page'])
    if 'symbol_library' in state:
        state['symbol_library']=[{**row,**({'definition_shapes':shapes(row['definition_shapes'])}
            if row.get('definition_shapes') is not None else {})} for row in state['symbol_library']]
    if version==1:
        # Old saved checkpoints cover the original page/object contract. New
        # records include the added native background/master-layer protection.
        state={k:v for k,v in state.items() if k not in {'readback_contract_version','master_page'}}
        state['pages']=[{k:v for k,v in page.items() if k not in {'background','master_layers','master_projection_offset_mm','master_shape_ids'}}
                        for page in state['pages']]
        for page in state['pages']:
            page['layers']=[{k:v for k,v in layer.items() if k not in {'master','special'}}
                            for layer in page.get('layers',[])]
    else:state['readback_contract_version']=2
    return _digest(reopened_content(state))


def _need(result):
    if not result.success:raise RuntimeError(f'{result.code}: {result.error}')
    return result.data


def _inputs(template_path,data_path,field_map,filename_column):
    template=Path(template_path).expanduser();data=Path(data_path).expanduser()
    if not template.is_absolute() or not data.is_absolute():raise ValueError('Use absolute template and CSV paths')
    template=template.resolve(strict=True);data=data.resolve(strict=True)
    if template.suffix.lower()!='.cdr' or data.suffix.lower()!='.csv':
        raise ValueError('A saved .cdr template and UTF-8 .csv source are required')
    raw=data.read_bytes();plan=plan_csv_merge(raw.decode('utf8'),field_map,filename_column)
    return template,data,_sha(template),hashlib.sha256(raw).hexdigest(),plan


def plan_data_merge(template_path:str,data_path:str,field_map:dict[str,list[dict]],
                    filename_column:str,preview_records:int=3)->ToolResult:
    """Read a saved CDR/UTF-8 CSV and plan exact named-text replacements; no native changes."""
    try:
        if not 0<=preview_records<=50:raise ValueError('preview_records must be 0..50')
        template,data,th,dh,plan=_inputs(template_path,data_path,field_map,filename_column)
        return ToolResult.ok('CSV merge planned; native targets are preflighted on an isolated copy when executed',
            template_path=str(template),data_path=str(data),template_sha256=th,data_sha256=dh,
            record_count=len(plan['records']),columns=plan['columns'],
            records=plan['records'][:preview_records],records_omitted=max(0,len(plan['records'])-preview_records))
    except Exception as exc:return ToolResult.fail(str(exc),code='DATA_MERGE_PLAN_FAILED')


def _write_manifest(path,manifest):
    temporary=path.with_name(path.name+'.'+uuid.uuid4().hex[:8]+'.tmp')
    with temporary.open('x',encoding='utf8') as stream:
        json.dump(manifest,stream,ensure_ascii=False,indent=2)
    temporary.replace(path)


@contextmanager
def _job_lock(path,on_error=None):
    # CorelDRAW is a Windows host. The OS releases this lock if the process dies;
    # a stale filename therefore does not strand an interrupted batch.
    import msvcrt
    with path.open('a+b') as stream:
        if stream.tell()==0:stream.write(b'\0');stream.flush()
        stream.seek(0)
        try:msvcrt.locking(stream.fileno(),msvcrt.LK_NBLCK,1)
        except OSError as exc:raise RuntimeError('DATA_MERGE_RUNNING: this output/request is already executing') from exc
        try:yield
        except Exception as exc:
            if on_error is not None:on_error(exc)
            raise
        finally:stream.seek(0);msvcrt.locking(stream.fileno(),msvcrt.LK_UNLCK,1)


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
            if (len(matches)!=1 or matches[0]['native_type']!=6
                    or not matches[0].get('editable_text') or matches[0].get('text')!=normalize_paragraphs(op['value'])):
                raise RuntimeError(f"DATA_MERGE_READBACK_FAILED: page {page['page_index']} / {op['target']}")


def _verify_file(path,expected,record,timeout):
    version=record.get('verification_readback_contract_version',1)
    opened=_need(live.open_existing_document(str(path)));sid=opened['session_id']
    try:
        # v21 reopens on page1. DrawingOrigin is relative to the active page;
        # preserve its protection by comparing in the same explicit page frame
        # used for the pre-save snapshot, including differently sized pages.
        verification_page=record['pages'][-1]['page_index']
        _need(live.bind_document_page(sid,verification_page))
        if not opened['opened_new']:
            # Reconcile an owned output left open across a prior interruption.
            # Check all native content before saving/closing that exact file.
            if _content(_snapshot(sid,timeout,contract_version=version),version)!=expected:
                raise RuntimeError('DATA_MERGE_OUTPUT_CHANGED: open output differs from the recorded content')
            _need(live.save_current_document(sid));_close(sid);sid=None
            sid=_need(live.open_existing_document(str(path)))['session_id']
            _need(live.bind_document_page(sid,verification_page))
        state=_snapshot(sid,timeout,contract_version=version)
        if _content(state,version)!=expected:raise RuntimeError('DATA_MERGE_REOPEN_FAILED: complete CDR content differs')
        _verify_values(state,record)
    finally:
        if sid is not None:_close(sid)
    return _sha(path)


def _record(template,template_hash,path,record,row,manifest,manifest_path,workdir,timeout,preflight):
    working=workdir/f"{record['row_number']:06d}-{uuid.uuid4().hex[:8]}.cdr"
    with template.open('rb') as source,working.open('xb') as target:shutil.copyfileobj(source,target)
    if _sha(working)!=template_hash:raise RuntimeError('DATA_MERGE_SOURCE_CHANGED: template changed while copying')
    sid=None
    try:
        sid=_need(live.open_existing_document(str(working)))['session_id']
        row.update(working_copy=str(working),session_id=sid,status='editing');_write_manifest(manifest_path,manifest)
        if preflight:_preflight(sid,preflight,timeout)
        for page in record['pages']:
            _need(live.bind_document_page(sid,page['page_index']))
            revision=live.session_manager.get(sid).revision
            _need(live.apply_operations(sid,revision,'CSV record '+str(record['row_number']),page['operations'],
                f"merge-{uuid.uuid4().hex}",record_process=False,timeout_seconds=timeout,response_scope='changed'))
        final=_snapshot(sid,timeout);_verify_values(final,record)
        row.update(status='ready_to_save',expected_content_sha256=_content(final),
            readback_contract_version=final.get('readback_contract_version',1),
            verification_page_index=record['pages'][-1]['page_index']);_write_manifest(manifest_path,manifest)
        _need(live.save_document_as(sid,str(path),overwrite=False))
        _close(sid);sid=None;row['session_id']=None
        proof={**record,'verification_readback_contract_version':row['readback_contract_version']}
        digest=_verify_file(path,row['expected_content_sha256'],proof,timeout)
        row.update(status='verified',sha256=digest);_write_manifest(manifest_path,manifest)
    finally:
        if sid is not None:
            session=live.session_manager.get(sid)
            if not session.recovery_required:
                # Preserve a failed variant on its task-owned copy; never save
                # or close the user's original template or another document.
                _need(live.save_current_document(sid));_close(sid);row['session_id']=None
        if row.get('status')=='verified' and working.exists() and _sha(working)==template_hash:
            working.unlink()


def merge_csv_records(template_path:str,data_path:str,field_map:dict[str,list[dict]],filename_column:str,
                      output_dir:str,request_id:str,expected_template_sha256:str,expected_data_sha256:str,
                      timeout_seconds:float|None=None)->ToolResult:
    """Generate editable CDR variants, verify every saved file, and resume the same request.

    Obtain the input hashes from plan_data_merge. The original template is never
    opened or edited. Completed outputs are reused only while their bytes match;
    a save interrupted before verification is checked without repeating its edit.
    """
    manifest=None;manifest_path=None
    try:
        timeout=live.operation_timeout(timeout_seconds)
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,80}',request_id):raise ValueError('request_id must use 1..80 letters/digits/_/-')
        template,data,th,dh,plan=_inputs(template_path,data_path,field_map,filename_column)
        if th!=expected_template_sha256 or dh!=expected_data_sha256:
            raise RuntimeError('DATA_MERGE_SOURCE_CHANGED: re-plan the changed template/CSV before execution')
        output=Path(output_dir).expanduser()
        if not output.is_absolute():raise ValueError('output_dir must be absolute')
        output=output.resolve();live._validated_destination(str(output/'merge-path-check.cdr'),suffixes={'.cdr'},overwrite=True)
        output.mkdir(parents=True,exist_ok=True)
        manifest_path=output/f'coreldraw-merge-{request_id}.json'
        identity=_digest({'template_path':str(template),'data_path':str(data),'template_sha256':th,
            'data_sha256':dh,'output_dir':str(output),'plan':plan})
        def record_failure(exc):
            # Persist while still holding the same OS lock; another recovery
            # request cannot race an old exception and have its progress lost.
            if manifest is not None:
                manifest.update(status='failed',error=str(exc));_write_manifest(manifest_path,manifest)
        with _job_lock(output/f'.coreldraw-merge-{request_id}.lock',record_failure):
            if manifest_path.exists():
                manifest=json.loads(manifest_path.read_text(encoding='utf8'))
                if manifest.get('schema')!='coreldraw-data-merge/v1' or manifest.get('identity')!=identity:
                    manifest=None;raise RuntimeError('DATA_MERGE_REQUEST_CONFLICT: request/output belongs to different inputs')
                rows=manifest.get('records')
                if (not isinstance(rows,list) or len(rows)!=len(plan['records']) or any(
                        not isinstance(row,dict) or any(row.get(k)!=record[k] for k in ('row_number','filename','record_sha256'))
                        for row,record in zip(rows,plan['records']))):
                    manifest=None;raise RuntimeError('DATA_MERGE_MANIFEST_INVALID: record identities/count differ from the original plan')
            else:
                collisions=[r['filename'] for r in plan['records'] if (output/r['filename']).exists()]
                if collisions:raise FileExistsError('DATA_MERGE_OUTPUT_EXISTS: '+', '.join(collisions[:10]))
                manifest={'schema':'coreldraw-data-merge/v1','identity':identity,'request_id':request_id,
                    'template_path':str(template),'data_path':str(data),'template_sha256':th,'data_sha256':dh,
                    'records':[{'row_number':r['row_number'],'filename':r['filename'],
                        'record_sha256':r['record_sha256'],'status':'pending'} for r in plan['records']]}
            manifest.update(status='running');manifest.pop('error',None);_write_manifest(manifest_path,manifest)
            workdir=output/f'.coreldraw-merge-{request_id}-work';workdir.mkdir(exist_ok=True)
            preflight=plan
            for record,row in zip(plan['records'],manifest['records']):
                path=output/record['filename']
                if _sha(template)!=th or _sha(data)!=dh:raise RuntimeError('DATA_MERGE_SOURCE_CHANGED: inputs changed during the batch')
                if row['status']=='verified':
                    if not path.is_file() or _sha(path)!=row['sha256']:
                        raise RuntimeError('DATA_MERGE_OUTPUT_CHANGED: '+str(path))
                    continue
                if path.exists():
                    if not row.get('expected_content_sha256'):raise FileExistsError('DATA_MERGE_OUTPUT_EXISTS: '+str(path))
                    proof={**record,'verification_readback_contract_version':row.get('readback_contract_version',1)}
                    row.update(sha256=_verify_file(path,row['expected_content_sha256'],proof,timeout),status='verified',session_id=None)
                    _write_manifest(manifest_path,manifest)
                else:
                    if row.get('session_id'):
                        raise RuntimeError('DATA_MERGE_RECOVERY_REQUIRED: reconcile the recorded native session before replaying this record')
                    _record(template,th,path,record,row,manifest,manifest_path,workdir,timeout,preflight)
                    preflight=None
            if _sha(template)!=th or _sha(data)!=dh:raise RuntimeError('DATA_MERGE_SOURCE_CHANGED: inputs changed during the batch')
            manifest.update(status='verified',source_bytes_unchanged=True);_write_manifest(manifest_path,manifest)
            if not any(workdir.iterdir()):workdir.rmdir()
            return ToolResult.ok('All CSV variants saved, reopened and verified',manifest_path=str(manifest_path),
                record_count=len(manifest['records']),source_bytes_unchanged=True,
                outputs=[{'row_number':r['row_number'],'path':str(output/r['filename']),'sha256':r['sha256']} for r in manifest['records']])
    except Exception as exc:
        return ToolResult.fail(str(exc),code='DATA_MERGE_FAILED',details={
            'manifest_path':str(manifest_path) if manifest_path else None,
            'verified_records':sum(r['status']=='verified' for r in (manifest or {}).get('records',[]))})
