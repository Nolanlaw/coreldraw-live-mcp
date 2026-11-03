"""A legacy text lookup must distinguish native curves (3) from text (6)."""
from types import SimpleNamespace

import pytest

from tools import text


@pytest.mark.parametrize('kind,expected',[(3,False),(6,True)])
def test_named_lookup_rejects_curves_and_returns_native_text(monkeypatch,kind,expected):
    shape=SimpleNamespace(Type=kind,StaticID=1,Name='target')
    if kind==6:shape.Text=SimpleNamespace(Story=SimpleNamespace(Text='editable'))
    doc=SimpleNamespace(ActivePage=SimpleNamespace(Shapes=lambda name:shape))
    monkeypatch.setattr(text,'get_connection',lambda:SimpleNamespace(app=SimpleNamespace(ActiveDocument=doc)))
    found=text._find_text_shape('target')
    assert (found is shape)==expected
    if not expected:assert found is None
