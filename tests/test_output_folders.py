"""Where results and the program's own records go."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))

from tools.live_parts.common import _data_root, _validated_destination


def test_results_may_be_saved_anywhere_unless_a_limit_is_set(tmp_path, monkeypatch):
    monkeypatch.delenv("COREL_OUTPUT_ROOT", raising=False)
    monkeypatch.setenv("COREL_DATA_ROOT", str(tmp_path / "records"))
    target = tmp_path / "桌面" / "图.pdf"
    assert _validated_destination(str(target), suffixes={".pdf"}, overwrite=False) == target.resolve()
    assert _data_root() == tmp_path / "records"


def test_the_limit_names_the_allowed_folder_and_holds_the_records(tmp_path, monkeypatch):
    allowed = tmp_path / "allowed"
    monkeypatch.setenv("COREL_OUTPUT_ROOT", str(allowed))
    monkeypatch.setenv("COREL_DATA_ROOT", str(tmp_path / "records"))
    with pytest.raises(PermissionError, match="allowed"):
        _validated_destination(str(tmp_path / "图.pdf"), suffixes={".pdf"}, overwrite=False)
    assert _data_root() == allowed
