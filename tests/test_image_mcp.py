"""File hashes and typed slices keep image batches on the existing write gate."""
import hashlib,json
from pathlib import Path
from PIL import Image
from core.models import ToolResult
from tools import live


def test_operation_file_uses_reviewed_slice_and_rejects_changed_file_before_native_calls(tmp_path,monkeypatch):
    target=tmp_path/'reviewed.json'
    ops=[{'op':'shape.move','shape_id':'a','x':1,'y':2},{'op':'shape.move','shape_id':'b','x':3,'y':4}]
    target.write_text(json.dumps(ops),encoding='utf8');digest=hashlib.sha256(target.read_bytes()).hexdigest();seen=[]
    def apply(*args,**kwargs):seen.append((args,kwargs));return ToolResult.ok('delegated')
    monkeypatch.setattr(live,'apply_operations',apply)
    out=live.apply_operation_file('session',7,'reviewed slice',str(target),digest,'request',offset=1,count=1)
    assert out.success and seen[0][0][0:2]==('session',7)
    assert seen[0][0][3]==[ops[1]] and seen[0][0][4]=='request'
    target.write_text('[]',encoding='utf8')
    assert not live.apply_operation_file('session',7,'x',str(target),digest,'request').success
    assert len(seen)==1


def test_operation_file_rejects_untyped_com_escape_without_native_calls(tmp_path,monkeypatch):
    target=tmp_path/'invalid.json';target.write_text('[{"op":"shape.execute_com","method":"Quit"}]',encoding='utf8')
    monkeypatch.setattr(live,'apply_operations',lambda *a,**k:(_ for _ in ()).throw(AssertionError('must not invoke native writer')))
    out=live.apply_operation_file('s',0,'invalid',str(target),hashlib.sha256(target.read_bytes()).hexdigest(),'r')
    assert not out.success and out.code=='OPERATION_FILE_FAILED'
    assert out.details['validation_errors'] and 'shape.execute_com'in out.error and 'corel_capabilities'in out.error


def test_analysis_tool_saves_hash_bound_artifact_without_corel_or_source_changes(tmp_path,monkeypatch):
    import pytest
    pytest.importorskip('rasterio');pytest.importorskip('numpy')
    source=tmp_path/'原始图.png';Image.new('RGBA',(4,3),(25,120,190,128)).save(source)
    original=source.read_bytes();target=tmp_path/'分析.json';monkeypatch.setenv('COREL_OUTPUT_ROOT',str(tmp_path))
    monkeypatch.setattr(live.session_manager,'list_documents',lambda:(_ for _ in ()).throw(AssertionError('analysis must not call Corel')))
    out=live.analyze_reference_image(str(source),str(target),page_width_mm=40,palette_colors=None,engine='none')
    assert out.success and source.read_bytes()==original
    data=json.loads(target.read_text(encoding='utf8'))
    assert len(data['regions'])==1 and data['regions'][0]['color_rgba']==[25,120,190,128]
    assert hashlib.sha256(target.read_bytes()).hexdigest()==out.data['analysis_sha256']
    assert data['coordinates']['page_height_mm']==30
    assert not live.analyze_reference_image(str(source),str(target),engine='none').success
