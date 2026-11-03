"""Corel destroys the deleted COM object immediately, including identity getters."""
import pytest

from core.operations import ShapeIndex,apply_operations_raw
from test_operations import Collection,Document,Shape


class NativeDeletedShape(Shape):
    def __init__(self,page,sid,name,kind=1,children=()):
        self.dead=False
        super().__init__(sid,kind,10,20,30,40)
        self.Name=name;self.page=page
        if kind==7:self.Shapes=Collection(list(children))

    def __getattribute__(self,name):
        if name in {'StaticID','Name','Type','Shapes'} and object.__getattribute__(self,'dead'):
            raise RuntimeError('The referenced object no longer exists')
        return object.__getattribute__(self,name)

    def Delete(self):
        if self.Type==7:
            for child in self.Shapes:child.dead=True
        self.page.Shapes.values.remove(self)
        self.dead=True


def test_delete_captures_identity_before_native_destruction_and_refreshes_index():
    doc=Document();page=doc.ActivePage
    doomed=NativeDeletedShape(page,10,'old')
    survivor=NativeDeletedShape(page,11,'retained')
    page.Shapes.values.extend((doomed,survivor));index=ShapeIndex(page)
    results=apply_operations_raw(doc,[{'op':'shape.delete','target':'old'},
      {'op':'shape.resize','target':'retained','width':30,'height':40}],index=index)
    assert results[0]['shape_id']=='10' and results[0]['name']=='old'
    assert results[0]['deleted_ids']==['10']
    assert set(index.by_id)=={'11'} and index.resolve('retained') is survivor
    with pytest.raises(ValueError,match='not found'):index.resolve('old')


def test_deleting_a_group_retires_all_descendant_handles_without_reading_dead_objects():
    doc=Document();page=doc.ActivePage
    children=[NativeDeletedShape(page,i,'child-'+str(i)) for i in (21,22)]
    group=NativeDeletedShape(page,20,'group',7,children)
    page.Shapes.values.append(group);index=ShapeIndex(page)
    result=apply_operations_raw(doc,[{'op':'shape.delete','target':'group'}],index=index)[0]
    assert set(result['deleted_ids'])=={'20','21','22'}
    assert not index.by_id and not index.by_name and not index.parent_paths
