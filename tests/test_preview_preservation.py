"""The preview uses complete state readback and returns image content intact."""
import sys
from pathlib import Path
from types import SimpleNamespace
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'server'))
from tools import live
from core.models import ToolResult


@pytest.mark.parametrize('changed',[False,True])
def test_preview_capture_accepts_before_snapshot_and_returns_image(monkeypatch,tmp_path,changed):
    monkeypatch.setenv('COREL_OUTPUT_ROOT',str(tmp_path))
    png=b'\x89PNG\r\n\x1a\nfixture'
    def export(filename,**kwargs):
        Path(filename).write_bytes(png)
        return ToolResult.ok('fixture',actual_width_px=1000,actual_height_px=700)
    monkeypatch.setattr(live.export_tools,'export_preview_png',export)
    def execute(session_id,action,**kwargs):
        assert kwargs['mutation'] is False and kwargs['with_before_snapshot'] is True
        before={'pages':[]};value=action(object(),before)
        after={'pages':[{}]} if changed else before
        value=kwargs['postflight'](object(),before,after,value)
        return {'result':value,'verification':{'before':'same','after':'same'}}
    monkeypatch.setattr(live,'session_manager',SimpleNamespace(execute=execute))
    if changed:
        with pytest.raises(RuntimeError,match='PREVIEW_CHANGED_NATIVE_STATE:.*pages/length'):
            live.view_document('owned-session')
        assert not list(tmp_path.iterdir())
        return
    content=live.view_document('owned-session')
    assert [item.type for item in content]==['text','image']
    assert content[1].mimeType=='image/png'
    assert not list(tmp_path.iterdir())
