import pytest

from core import text_flow as flow


@pytest.mark.parametrize("start,length,text", [
    (0, 0, ""), (0, 2, "a"), (-1, 1, "a"), (0, 1, "🧪"), (0, -1, "a"), (1, 1, "x"),
    (False, 1, "a"), (0, True, "a"), (0, 1, "\ud800"),
])
def test_identical_invalid_runs_are_rejected(start, length, text):
    bad = [dict(Start=start, Length=length, Text=text)]
    assert flow.rich_text_difference(bad, [bad[0].copy()])
    assert not flow.same_rich_text(bad, bad)


def test_both_sides_checked_even_with_numeric_equality():
    valid = [dict(Start=0, Length=1, Text="x")]
    wrong = [dict(Start=0, Length=1.0, Text="x")]
    assert valid == wrong
    assert not flow.same_rich_text(valid, wrong)
    assert not flow.same_rich_text(wrong, valid)


def test_complete_partitions_keep_linear_fast_path(monkeypatch):
    def rescan(*args):
        pytest.fail("ordinary partitions must not rescan runs")

    monkeypatch.setattr(flow, "slice_runs", rescan)
    rows = [dict(Start=i, Length=1, Text="a", Font="A") for i in range(1000)]
    assert flow.same_rich_text(rows, [row.copy() for row in rows])
    assert flow.same_rich_text(rows, [dict(Start=0, Length=1000, Text="a" * 1000, Font="A")])
    reordered = [dict(Start=2, Length=1, Text="\r"), dict(Start=0, Length=2, Text="🧪")]
    assert flow.same_rich_text(reordered, [r.copy() for r in reordered])
    assert flow.same_rich_text([], [])
