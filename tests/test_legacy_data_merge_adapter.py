"""Old public entry points must reach typed merge, without opening the original CDR."""
import csv
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.models import ToolResult
from tools import data_merge as legacy
from tools import data_merge_live as modern


@pytest.fixture
def route(tmp_path,monkeypatch):
    monkeypatch.setenv('COREL_OUTPUT_ROOT',str(tmp_path))
    template=tmp_path/'template.cdr';template.write_bytes(b'protected-original')
    calls=[]
    def generate(**kwargs):
        with Path(kwargs['data_path']).open(encoding='utf-8-sig',newline='') as stream:
            rows=list(csv.DictReader(stream))
        calls.append((kwargs,rows))
        assert kwargs['expected_template_sha256']==modern._sha(template)
        assert kwargs['expected_data_sha256']==modern._sha(kwargs['data_path'])
        return ToolResult.ok('Verified native variants',record_count=len(rows),outputs=[
            {'path':str(Path(kwargs['output_dir'])/(row[kwargs['filename_column']]+'.cdr'))} for row in rows])
    monkeypatch.setattr(modern,'merge_csv_records',generate)
    monkeypatch.setattr(legacy,'get_connection',lambda:SimpleNamespace(status=SimpleNamespace(connected=False)))
    return template,calls


def test_single_record_routes_named_fields_through_typed_verified_merge(route,tmp_path):
    template,calls=route
    result=legacy.merge_record(str(template),{'name':'地质图','code':'00123'},str(tmp_path/'001.cdr'))
    assert result.success,result
    assert len(calls)==1
    kwargs,rows=calls[0]
    assert rows[0]['name']=='地质图' and rows[0]['code']=='00123'
    assert kwargs['field_map']=={'name':[{'page_index':1,'target':'name'}],'code':[{'page_index':1,'target':'code'}]}
    assert result.data['replaced']=={'name':'地质图','code':'00123'}
    assert template.read_bytes()==b'protected-original'


def test_legacy_csv_reader_keeps_leading_zeros_empty_fields_and_first_headerless_row(tmp_path):
    path=tmp_path/'data.csv';path.write_text('code,note\n00123,\n00001,中文\n',encoding='utf8')
    result=legacy.read_excel_data(str(path));assert result.success,result
    assert result.data['records']==[{'code':'00123','note':''},{'code':'00001','note':'中文'}]
    no_header=legacy.read_excel_data(str(path),has_header=False);assert no_header.success
    assert no_header.data['records'][0]=={'col_0':'code','col_1':'note'}


def test_batch_naming_and_csv_values_are_preserved_without_silent_fallback(route,tmp_path):
    template,calls=route
    data=tmp_path/'data.csv';data.write_text('room,name\n0007,青山\n0008,南岭\n',encoding='utf8')
    result=legacy.batch_merge(str(template),str(data),str(tmp_path/'out'),'{room}_{name}')
    assert result.success,result
    kwargs,rows=calls[0]
    assert [row[kwargs['filename_column']] for row in rows]==['0007_青山','0008_南岭']
    assert result.data['succeeded']==2 and result.data['failed']==0


def test_unknown_naming_field_fails_before_native_merge(route,tmp_path):
    template,calls=route
    data=tmp_path/'data.csv';data.write_text('room\n0007\n',encoding='utf8')
    result=legacy.batch_merge(str(template),str(data),str(tmp_path/'out'),'{missing}')
    assert not result.success and not calls
