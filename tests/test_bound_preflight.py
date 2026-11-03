"""Preflight uses complete bound snapshots and the normal read-only guard."""
from types import SimpleNamespace
import pytest
from tools import live
from core.appearance import read_text_overflow


@pytest.mark.parametrize("fault", [False, True])
def test_bound_preflight_reuses_all_pages_and_requires_unchanged_fingerprint(monkeypatch, fault):
    snapshot = {"pages": [{"canvas": {"width": 210, "height": 297}, "shapes": []},
        {"canvas": {"width": 210, "height": 297}, "shapes": [{"shape_id": "nested-label", "native_type": 6,
         "parent_path": ["group"], "text": "", "text_runs": [], "text_overflow": True}]}]}
    def execute(session_id, action, **kwargs):
        assert session_id == "bound" and kwargs["with_before_snapshot"] is True
        assert kwargs.get("mutation", False) is False and kwargs["refresh_fingerprint"] is True
        result = action(None, snapshot)
        return {"result": result, "verification": {"before": "same", "after": "changed" if fault else "same"}, "revision": 4}
    monkeypatch.setattr(live, "session_manager", SimpleNamespace(execute=execute))
    result = live.preflight_document("bound", expected_page_mm=[210, 297])
    assert result.success is (not fault)
    if not fault:
        assert result.data["result"]["status"] == "fail"
        assert result.data["result"]["checks"]["text_overflow"]["overflow_items"][0]["page"] == 2
    else:
        assert "PREFLIGHT_CHANGED_NATIVE_STATE" in result.error


def test_unknown_native_overflow_is_not_silently_false():
    class Unreadable:
        @property
        def Overflow(self):
            raise RuntimeError("native read failed")
    assert read_text_overflow(SimpleNamespace(Text=Unreadable())) is None
    assert read_text_overflow(SimpleNamespace(Text=SimpleNamespace(Overflow=False))) is False
    assert read_text_overflow(SimpleNamespace(Text=SimpleNamespace(Overflow=-1))) is True


def test_artistic_text_has_no_frame_overflow_and_paragraph_failures_remain_unknown():
    class NativeText:
        def __init__(self,kind):self.Type=kind
        @property
        def Overflow(self):raise RuntimeError('No frame is available')
    for kind in (0,2):assert read_text_overflow(SimpleNamespace(Text=NativeText(kind))) is False
    for kind in (1,3):assert read_text_overflow(SimpleNamespace(Text=NativeText(kind))) is None
