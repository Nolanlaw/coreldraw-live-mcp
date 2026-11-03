"""Rejected native preparation keeps its original error and releases COM first."""
from types import SimpleNamespace
import pytest
from core import mesh_node_native as native


def test_preparation_cleanup_releases_com_cycles_before_removing_owned_files(monkeypatch):
    calls = []
    temporary = SimpleNamespace(name="E:/owned-mesh-stage", cleanup=lambda: calls.append("cleanup"))
    monkeypatch.setattr(native.gc, "collect", lambda: calls.append("collect"))
    assert native._cleanup_mesh_staging(temporary) == {"released": True}
    assert calls == ["collect", "cleanup"]


def test_cleanup_file_lock_never_replaces_the_authoritative_preparation_error(monkeypatch, tmp_path):
    def locked():
        raise PermissionError("native file still held")
    temporary = SimpleNamespace(name=str(tmp_path), cleanup=locked)
    monkeypatch.setattr(native.tempfile, "TemporaryDirectory", lambda **kwargs: temporary)
    monkeypatch.setattr(native.gc, "collect", lambda: None)
    monkeypatch.setattr(native, "ZipFile", lambda path: (_ for _ in ()).throw(ValueError("authoritative validation failure")))
    page = SimpleNamespace(Activate=lambda: None)
    selection = SimpleNamespace(CreateSelection=lambda: None)
    app = SimpleNamespace(ActiveToolStateGuid="original-tool", ActiveSelectionRange=selection,
                          CreateStructSaveAsOptions=lambda: object())
    doc = SimpleNamespace(Application=app, ActivePage=page, FilePath="E:/source", Name="source.cdr",
                          Dirty=False, Activate=lambda: None)
    scratch = SimpleNamespace(SaveAs=lambda *args: None, Close=lambda: None, Dirty=False)
    shape = SimpleNamespace(Type=20, Locked=False, Layer=SimpleNamespace(Editable=True),
                            Effects=SimpleNamespace(Count=0), LeftX=1, BottomY=2, SizeWidth=3, SizeHeight=4,
                            CreateDocumentFrom=lambda flag: scratch)
    with pytest.raises(ValueError, match="authoritative validation failure") as caught:
        native.prepare_mesh_node_plan(shape, {"op": "fill.set_mesh_nodes"}, doc)
    assert caught.value.mesh_staging_cleanup["released"] is False
    assert caught.value.mesh_staging_cleanup["deferred_directory"] == str(tmp_path)
    assert "native file still held" in caught.value.mesh_staging_cleanup["error"]
