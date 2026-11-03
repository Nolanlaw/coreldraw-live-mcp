"""Effective inherited outlines must stay protected across native conversion."""
import json
from pathlib import Path
import sys
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
import core.appearance as appearance


class NativeStyle:
    def __init__(self, local, effective=None):
        self.local = local
        self.effective = effective if effective is not None else local

    def GetOverridePropertyNames(self):
        return tuple(self.local)

    def GetAllPropertyNames(self):
        return tuple(self.effective)

    def GetPropertyAsString(self, name):
        return json.dumps(self.local.get(name, self.effective.get(name)))

    def GetProperty(self, name):
        value = self.effective[name]
        return NativeStyle(value)


def read(local_outline, effective_outline, monkeypatch):
    monkeypatch.setattr(appearance, "resolved_native_style", appearance._resolved_native_style_reference)
    style = NativeStyle({"outline": local_outline}, {"outline": effective_outline})
    shape = SimpleNamespace(_oleobj_=object(), Type=1, Style=style)
    return appearance.read_native_styles(shape)


def test_native_outline_inheritance_and_materialized_defaults_are_equivalent(monkeypatch):
    effective = {"width": "0.2", "angle": "0", "aspect": "100", "endCaps": "0"}
    inherited = read({"width": "0.2"}, effective, monkeypatch)
    materialized = read(dict(effective), effective, monkeypatch)
    assert inherited == materialized
    assert inherited["outline"] == effective


def test_native_outline_actual_inherited_changes_remain_visible(monkeypatch):
    old = read({"width": "0.2"}, {"width": "0.2", "endCaps": "0"}, monkeypatch)
    changed = read({"width": "0.2"}, {"width": "0.2", "endCaps": "2"}, monkeypatch)
    assert old != changed
    assert changed["outline"]["endCaps"] == "2"
