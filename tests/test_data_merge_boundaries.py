"""Windows basename rules and CSV newline fidelity at the production boundary."""
import csv
import io

import pytest

from core.data_merge import DataMergeError, plan_csv_merge


MAP={'value':[{'page_index':1,'target':'label'}]}


@pytest.mark.parametrize('name',['COM¹','LPT².txt','com³.cdr','NUL .cdr'])
def test_native_windows_reserved_device_aliases_are_rejected(name):
    with pytest.raises(DataMergeError):
        plan_csv_merge(f'value,file\ntext,{name}\n',MAP,'file')


def test_old_mac_csv_newlines_and_quoted_crlf_are_preserved():
    plan=plan_csv_merge('value,file\r"first\r\nsecond",001\r',MAP,'file')
    assert plan['records'][0]['values']['value']=='first\r\nsecond'
    assert plan['records'][0]['filename']=='001.cdr'


def test_periods_inside_a_basename_do_not_traverse_directories():
    plan=plan_csv_merge('value,file\ntext,report..v2\n',MAP,'file')
    assert plan['records'][0]['filename']=='report..v2.cdr'


def test_header_only_csv_cannot_succeed_as_an_empty_native_batch():
    with pytest.raises(DataMergeError,match='record'):
        plan_csv_merge('value,file\n',MAP,'file')


def test_unicode_normalization_collision_is_rejected_before_first_output():
    stream=io.StringIO(newline=''); writer=csv.writer(stream)
    writer.writerows([['value','file'],['one','café'],['two','cafe\u0301']])
    with pytest.raises(DataMergeError):
        plan_csv_merge(stream.getvalue(),MAP,'file')
