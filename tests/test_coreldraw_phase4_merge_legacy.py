from unittest.mock import Mock

import pytest

from tools import data_merge as legacy, data_merge_live as modern


@pytest.mark.parametrize("pattern", ["../out_escape", r"..\out_escape", r"C:\abs\out.cdr",
                                     "NUL", "CONIN$", "same", "{value}"])
def test_invalid_name_never_stages_legacy_csv(tmp_path, monkeypatch, pattern):
    monkeypatch.setenv("COREL_OUTPUT_ROOT", str(tmp_path))
    execute = Mock(side_effect=AssertionError("invalid plan reached native execution"))
    monkeypatch.setattr(modern, "merge_csv_records", execute)
    template, source, output = tmp_path / "t.cdr", tmp_path / "in.csv", tmp_path / "out"
    template.write_bytes(b"original")
    source.write_bytes(b"value\nA\na.CDR\n")
    result = legacy.batch_merge(str(template), str(source), str(output), naming_pattern=pattern)
    assert not result.success
    execute.assert_not_called()
    assert not output.exists()


def test_later_planning_failure_removes_only_its_input(tmp_path, monkeypatch):
    monkeypatch.setenv("COREL_OUTPUT_ROOT", str(tmp_path))
    sentinel = tmp_path / ".coreldraw-legacy-other-input"
    sentinel.mkdir()
    (sentinel / "records.csv").write_bytes(b"previous")
    result = legacy.merge_record(str(tmp_path / "missing.cdr"), {"value": "X"}, str(tmp_path / "X.cdr"))
    assert not result.success
    assert list(tmp_path.iterdir()) == [sentinel]
    assert (sentinel / "records.csv").read_bytes() == b"previous"
