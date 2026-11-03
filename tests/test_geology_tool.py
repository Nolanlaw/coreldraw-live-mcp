import hashlib
import json
import os
import pytest

from tools.geology import plan_geological_diagram


def test_plan_tool_preserves_source_and_writes_replayable_operations(tmp_path, monkeypatch):
    monkeypatch.setenv('COREL_OUTPUT_ROOT', str(tmp_path))
    source=tmp_path/'assays.json'
    source.write_text(json.dumps({'kind':'ree','samples':[{'sample_id':'001','unit':'ppm',
        'analytes':{'Sm':0.148,'Eu':0.0563,'Gd':0.199,'Ce':'<0.05'}}]}),encoding='utf8')
    before=source.read_bytes();target=tmp_path/'operations.json'
    result=plan_geological_diagram(str(source),str(target))
    assert result.success, result.error
    operations=json.loads(target.read_text(encoding='utf8'))
    metadata=json.loads((tmp_path/'operations.metadata.json').read_text(encoding='utf8'))
    assert source.read_bytes()==before
    assert result.data['operations_sha256']==hashlib.sha256(target.read_bytes()).hexdigest()
    assert operations and metadata['analysis']['samples'][0]['assays']['Ce']['censored']
    assert metadata['analysis']['samples'][0]['anomalies']['eu_anomaly']==pytest.approx(1.0)
    second=plan_geological_diagram(str(source),str(target))
    assert not second.success and source.read_bytes()==before


def test_spider_requires_an_explicit_reference_and_cannot_overwrite_input(tmp_path, monkeypatch):
    monkeypatch.setenv('COREL_OUTPUT_ROOT', str(tmp_path))
    source=tmp_path/'input.json'
    source.write_text(json.dumps({'kind':'spider','samples':[]}),encoding='utf8')
    result=plan_geological_diagram(str(source),str(tmp_path/'output.json'))
    assert not result.success and 'reference_model' in result.error
    assert not (tmp_path/'output.json').exists()
    result=plan_geological_diagram(str(source),str(source),overwrite=True)
    assert not result.success and 'overwrite its geological input' in result.error


@pytest.mark.skipif(os.name!='nt',reason='Windows rename provides the exclusive output boundary')
def test_concurrent_metadata_creation_is_reported_without_overwriting(tmp_path,monkeypatch):
    monkeypatch.setenv('COREL_OUTPUT_ROOT',str(tmp_path))
    source=tmp_path/'source.json';source.write_text(json.dumps({'kind':'rose','azimuths':[10,20]}),encoding='utf8')
    target=tmp_path/'operations.json';metadata=tmp_path/'operations.metadata.json'
    rename=os.rename
    def competing_creation(src,dst):
        if str(dst).endswith('.metadata.json'):
            metadata.write_text('created by someone else',encoding='utf8')
        return rename(src,dst)
    monkeypatch.setattr(os,'rename',competing_creation)
    result=plan_geological_diagram(str(source),str(target))
    assert not result.success and result.details['written_paths']==[str(target)]
    assert metadata.read_text(encoding='utf8')=='created by someone else'
    assert not list(tmp_path.glob('.geology-*'))
