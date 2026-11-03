"""Selection-dependent native calls must preserve unrelated human selection."""
from types import SimpleNamespace as S
import pytest
from core.selection import selection_scope


def document(initial):
    doc=S(SelectionRange=list(initial))
    def clear():doc.SelectionRange=[]
    def make_range():
        selected=[]
        return S(Add=selected.append,CreateSelection=lambda:setattr(doc,'SelectionRange',selected[:]))
    doc.ClearSelection=clear;doc.Application=S(CreateShapeRange=make_range)
    return doc


@pytest.mark.parametrize('initial',[[],['protected'],['one','two']])
@pytest.mark.parametrize('fail',[False,True])
def test_only_target_receives_selection_dependent_edit_and_prior_selection_returns(initial,fail):
    doc=document(initial);target=S(CreateSelection=lambda:setattr(doc,'SelectionRange',['target']))
    changed=[]
    def edit():
        with selection_scope(doc,target):
            changed.extend(doc.SelectionRange)
            if fail:raise RuntimeError('native failure')
    if fail:
        with pytest.raises(RuntimeError,match='native failure'):edit()
    else:edit()
    assert changed==['target']
    assert doc.SelectionRange==initial


def test_creation_scope_preserves_selection_after_factory_selects_new_object():
    doc=document(['existing'])
    with selection_scope(doc):doc.SelectionRange=['new-dimension']
    assert doc.SelectionRange==['existing']
