"""Native adapter seams, exercised without activating the host."""
import hashlib
from pathlib import Path
import os
import sys
from types import SimpleNamespace

import pytest

from core import tables, text_edits
from tools import text


def test_frozen_editors():
    for name in ("_get_text_content", "_set_text_content", "_set_text_size", "_set_text_font", "_set_text_bold"):
        assert getattr(text, name) is getattr(text_edits, name)


@pytest.mark.parametrize("fail", [False, True])
def test_binding_staging_uses_exclusive_temporary(tmp_path, monkeypatch, fail):
    library = tmp_path / "sample.tlb"
    library.write_bytes(b"test")
    root = tmp_path / "output" / ".table-binding"
    root.mkdir(parents=True)
    stamp = hashlib.sha256(b"test" + sys.implementation.cache_tag.encode() + b"1").hexdigest()[:20]
    sentinel = root / f"TableToolOM_{stamp}.{os.getpid()}.tmp"
    sentinel.write_bytes(b"unrelated")
    generated = root / f"TableToolOM_{stamp}.py"

    def generate(lib, file, bForDemand):
        assert Path(file.name).parent == root
        assert Path(file.name) != sentinel
        file.write("ITableShape = 'tested'\n")
        if fail:
            raise RuntimeError("SDK fault")

    client = SimpleNamespace(genpy=SimpleNamespace(makepy_version=1),
                             makepy=SimpleNamespace(GenerateFromTypeLibSpec=generate))
    monkeypatch.setitem(sys.modules, "win32com.client", client)
    monkeypatch.setitem(sys.modules, "pythoncom", SimpleNamespace(
        QueryPathOfRegTypeLib=lambda *args: str(library), LoadTypeLib=lambda path: path))
    monkeypatch.setitem(sys.modules, "pywintypes", SimpleNamespace(IID=str))
    monkeypatch.setattr(tables, "__file__", str(tmp_path / "server" / "core" / "tables.py"))
    tables._table_class.cache_clear()
    try:
        if fail:
            with pytest.raises(RuntimeError, match="SDK fault"):
                tables._table_class()
        else:
            assert tables._table_class() == "tested"
        assert generated.exists() is not fail
        assert sentinel.read_bytes() == b"unrelated"
        assert list(root.glob("*.tmp")) == [sentinel]
    finally:
        tables._table_class.cache_clear()
        sys.modules.pop("_corel_table_" + stamp, None)
