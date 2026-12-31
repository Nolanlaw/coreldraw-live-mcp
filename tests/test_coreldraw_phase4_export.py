"""Publish exports only after source readback and successful staging."""
from pathlib import Path

import pytest

from test_coreldraw_phase1_tx_protocol import bridge, live


@pytest.mark.parametrize("fault", ["drift", "empty", "failure", None])
def test_atomic_overwrite(bridge, tmp_path, monkeypatch, fault):
    target = tmp_path / "old.png"
    target.write_bytes(b"prior artifact")
    outputs = []

    def export(path, doc=None, **kwargs):
        outputs.append(Path(path))
        if fault == "drift":
            doc.ActivePage.Shapes(1).PositionX += 1
        Path(path).write_bytes(b"" if fault == "empty" else b"new artifact")
        if fault == "failure":
            raise OSError("write failed")
        return live.ToolResult.ok("saved", path=path)

    monkeypatch.setattr(live.export_tools, "export_png", export)
    result = live.export_document(bridge.sid, "png", str(target), overwrite=True)
    assert result.success == (fault is None)
    assert target.read_bytes() == (b"prior artifact" if fault else b"new artifact")
    assert outputs[0].parent == target.parent and outputs[0].suffix == ".png"
    assert outputs[0] != target and not outputs[0].exists()
    if not fault:
        assert result.data["result"]["path"] == str(target)
