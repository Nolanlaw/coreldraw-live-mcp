"""Real filesystem boundaries and recovery without replaying an already saved record."""
import hashlib
import json
from pathlib import Path
from copy import deepcopy

import pytest

from tools import data_merge_live as merge
from core.models import ToolResult


@pytest.fixture
def job(tmp_path,monkeypatch):
    monkeypatch.setenv('COREL_OUTPUT_ROOT',str(tmp_path))
    template=tmp_path/'template.cdr';template.write_bytes(b'protected-template')
    data=tmp_path/'data.csv';data.write_text('name,file\n地质图,001\nLabel 2,002\n',encoding='utf8')
    output=tmp_path/'output'
    kwargs=dict(template_path=str(template),data_path=str(data),field_map={'name':[{'page_index':1,'target':'name'}]},
        filename_column='file',output_dir=str(output),request_id='native-merge',
        expected_template_sha256=merge._sha(template),expected_data_sha256=merge._sha(data))
    edits=[];reads=[]
    def record(template,template_hash,path,record,row,manifest,manifest_path,workdir,timeout,preflight):
        edits.append(record['row_number']);payload=record['values']['name'].encode('utf8')
        row.update(expected_content_sha256=hashlib.sha256(payload).hexdigest(),status='ready_to_save')
        merge._write_manifest(manifest_path,manifest);path.write_bytes(payload)
        row.update(status='verified',sha256=merge._sha(path));merge._write_manifest(manifest_path,manifest)
    def verify(path,expected,record,timeout):
        reads.append(record['row_number'])
        assert merge._sha(path)==expected
        assert path.read_text(encoding='utf8')==record['values']['name']
        return merge._sha(path)
    monkeypatch.setattr(merge,'_record',record);monkeypatch.setattr(merge,'_verify_file',verify)
    return kwargs,edits,reads,record


def test_completed_request_reuses_verified_bytes_and_preserves_sources(job):
    kwargs,edits,reads,_=job
    first=merge.merge_csv_records(**kwargs);assert first.success,first
    assert [r['path'].rsplit('\\',1)[-1] for r in first.data['outputs']]==['001.cdr','002.cdr']
    assert edits==[1,2]
    second=merge.merge_csv_records(**kwargs);assert second.success,second
    assert edits==[1,2] and not reads
    assert merge._sha(kwargs['template_path'])==kwargs['expected_template_sha256']
    assert merge._sha(kwargs['data_path'])==kwargs['expected_data_sha256']


def test_save_then_interrupt_is_verified_without_repeating_the_native_edit(job,monkeypatch):
    kwargs,edits,reads,normal=job
    def interrupted(template,template_hash,path,record,row,manifest,manifest_path,workdir,timeout,preflight):
        edits.append(record['row_number']);payload=record['values']['name'].encode('utf8')
        row.update(expected_content_sha256=hashlib.sha256(payload).hexdigest(),status='ready_to_save')
        merge._write_manifest(manifest_path,manifest);path.write_bytes(payload)
        raise RuntimeError('Injected interruption after native Save As')
    monkeypatch.setattr(merge,'_record',interrupted)
    failed=merge.merge_csv_records(**kwargs);assert not failed.success
    monkeypatch.setattr(merge,'_record',normal)
    resumed=merge.merge_csv_records(**kwargs);assert resumed.success,resumed
    assert edits==[1,2] and reads==[1]


def test_existing_output_rejected_before_any_record_is_edited(job):
    kwargs,edits,_,_=job
    output=Path(kwargs['output_dir']);output.mkdir()
    existing=output/'002.cdr';existing.write_bytes(b'user-owned')
    result=merge.merge_csv_records(**kwargs)
    assert not result.success and 'OUTPUT_EXISTS' in result.error and not edits
    assert existing.read_bytes()==b'user-owned' and not (output/'001.cdr').exists()


def test_source_change_rejected_before_creating_output_directory(job):
    kwargs,edits,_,_=job
    Path(kwargs['data_path']).write_text('name,file\nChanged,001\n',encoding='utf8')
    result=merge.merge_csv_records(**kwargs)
    assert not result.success and 'SOURCE_CHANGED' in result.error and not edits
    assert not Path(kwargs['output_dir']).exists()


def test_verified_output_changed_by_user_is_preserved_and_not_replayed(job):
    kwargs,edits,_,_=job
    first=merge.merge_csv_records(**kwargs);assert first.success
    path=Path(first.data['outputs'][0]['path']);path.write_bytes(b'user edit')
    result=merge.merge_csv_records(**kwargs)
    assert not result.success and 'OUTPUT_CHANGED' in result.error and edits==[1,2]
    assert path.read_bytes()==b'user edit'


def test_reused_request_with_different_mapping_does_not_rewrite_its_manifest(job):
    kwargs,edits,_,_=job
    first=merge.merge_csv_records(**kwargs);assert first.success
    manifest=Path(first.data['manifest_path']);saved=manifest.read_bytes()
    kwargs['field_map']={'name':[{'page_index':1,'target':'other'}]}
    result=merge.merge_csv_records(**kwargs)
    assert not result.success and 'REQUEST_CONFLICT' in result.error and edits==[1,2]
    assert manifest.read_bytes()==saved


def test_incomplete_manifest_cannot_silently_drop_the_remaining_records(job):
    kwargs,edits,_,_=job
    first=merge.merge_csv_records(**kwargs);assert first.success
    path=Path(first.data['manifest_path']);value=json.loads(path.read_text(encoding='utf8'))
    value['records'].pop();path.write_text(json.dumps(value),encoding='utf8');saved=path.read_bytes()
    result=merge.merge_csv_records(**kwargs)
    assert not result.success and 'MANIFEST' in result.error and edits==[1,2]
    assert path.read_bytes()==saved


def test_pending_native_session_is_reconciled_before_any_replay(job):
    kwargs,edits,_,_=job
    first=merge.merge_csv_records(**kwargs);assert first.success
    path=Path(first.data['manifest_path']);value=json.loads(path.read_text(encoding='utf8'))
    value['records'][0].update(status='editing',session_id='unknown-native-session')
    Path(first.data['outputs'][0]['path']).unlink()
    path.write_text(json.dumps(value),encoding='utf8')
    result=merge.merge_csv_records(**kwargs)
    assert not result.success and 'RECOVERY_REQUIRED' in result.error and edits==[1,2]


def test_real_os_lock_prevents_a_second_writer_and_releases_after_failure(tmp_path):
    path=tmp_path/'job.lock'
    with merge._job_lock(path):
        with pytest.raises(RuntimeError,match='DATA_MERGE_RUNNING'):
            with merge._job_lock(path):raise AssertionError('A second writer acquired the job')
    with pytest.raises(ValueError):
        with merge._job_lock(path):raise ValueError('owned test failure')
    with merge._job_lock(path):pass


@pytest.mark.parametrize('already_open',[False,True])
def test_reopen_checks_the_same_page_origin_without_discarding_origin_protection(tmp_path,monkeypatch,already_open):
    # Native v21 exposes a different drawing origin on differently sized pages.
    # An existing saved output must be read in the same bound frame as before Save As.
    path=tmp_path/'001.cdr';path.write_bytes(b'saved-native-output')
    state={'unit':3,'reference_point':3,'origin':[-60,-35],'pages':[
        {'canvas':{'width':100,'height':60,'native_units_to_mm':1},'layers':[],'shapes':[]},
        {'canvas':{'width':120,'height':70,'native_units_to_mm':1},'layers':[],'shapes':[
            {'shape_id':'1','name':'label','native_type':6,'parent_path':[],
             'editable_text':True,'text':'hello','bounds':{'x':10,'y':10,'width':20,'height':5}}]}]}
    record={'pages':[{'page_index':2,'operations':[{'target':'label','value':'hello'}]}]}
    events=[];active={'page':1,'opens':0}
    def opened(path):
        active['page']=1;active['opens']+=1
        return ToolResult.ok(session_id='s',opened_new=not already_open or active['opens']>1)
    def bind(sid,page_index):
        events.append(('bind',page_index));active['page']=page_index
        return ToolResult.ok()
    def snapshot(sid,timeout,contract_version=None):
        assert contract_version==1
        events.append(('snapshot',active['page']));value=deepcopy(state)
        if active['page']==1:value['origin']=[-50,-30]
        return value
    monkeypatch.setattr(merge.live,'open_existing_document',opened)
    monkeypatch.setattr(merge.live,'bind_document_page',bind)
    monkeypatch.setattr(merge.live,'save_current_document',lambda sid:ToolResult.ok())
    monkeypatch.setattr(merge,'_snapshot',snapshot)
    monkeypatch.setattr(merge,'_close',lambda sid:events.append(('close',sid)))
    result=merge._verify_file(path,merge._content(state),record,1800)
    assert result==merge._sha(path)
    assert all(page==2 for event,page in events if event=='snapshot')
    assert [page for event,page in events if event=='bind']==[2]*(2 if already_open else 1)
