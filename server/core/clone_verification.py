"""Preserve clone graphs and verify native copy/linked-property readback."""
from core.clones import CLONE_LINK_FLAGS,CLONE_OP_NAMES

PAINT={'FillLinked':{'fill','fill_details'},'OutlineLinked':{'outline'}}
GEOMETRY={'bounds','curve','display_curve','node_count','native_shape','rotation_degrees'}
GEOMETRY_OPS={'shape.move','shape.resize','shape.set_bounds','shape.rotate','shape.flip','shape.skew','shape.align',
    'curve.set_paths','curve.node_move','curve.node_set_type'}

def _fail(message):raise RuntimeError('PRESERVATION_FAILED: clone '+message)
def _assert_same(a,b,message):
    if a!=b:_fail(message)

def _surface(item):
    return {k:v for k,v in item.items() if k not in {'shape_id','name','clone','native_styles'}}

def _child_links(op, sid, old, new, allow):
    kind = op["op"]
    _assert_same(new.get('parent_id'),old['parent_id'],'parent changed')
    _assert_same(new.get('child_ids'),old['child_ids'],'children changed')
    links=set()
    if kind.startswith('fill.'):links.add('FillLinked')
    if kind=='outline.set':links.add('OutlineLinked')
    if kind in GEOMETRY_OPS:links.update({'ShapeLinked','TransformLinked'})
    if kind in CLONE_OP_NAMES:
        requested={native for key,native in CLONE_LINK_FLAGS if kind=='clone.restore_links' or op.get(key) is True}
        links.update(requested)
        if any(not new['links'][flag] for flag in requested):_fail('requested property was not restored')
        for flag in requested:
            if flag in PAINT:allow(sid,PAINT[flag])
            elif flag in {'ShapeLinked','TransformLinked'}:allow(sid,GEOMETRY)
            elif flag=='BitmapColorMaskLinked' and not old['links'][flag]:
                _fail('bitmap mask restoration needs native mask readback')
    if links:
        expected={**old,'links':{**old['links'],**{flag:new['links'][flag] for flag in links}}}
        _assert_same(new,expected,'unrequested relationship change')
        allow(sid,{'clone'})


def _check_creations(creations, proofs, previous, current):
    for sid,(op,row) in creations.items():
        proof=proofs.get(sid)
        if proof is None:_fail('creation copy proof missing')
        parent=row['source_id'];source=previous[parent];child=current[sid]
        _assert_same(proof['parent_id'],parent,'copy proof parent differs')
        _assert_same(_surface(proof['source']),_surface(current[parent]),'copy proof master is stale')
        _assert_same(_surface(proof['at_source']),_surface(source),'native copied content differs')
        _assert_same(proof['source_native_styles'],row['source_native_styles_before'],'master effective paint changed during creation')
        _assert_same(child.get('native_styles'),row['source_native_styles_before'],'native copied style differs')
        for key,offset in (('x',op.get('dx_mm',0)),('y',op.get('dy_mm',0))):
            if abs(child['bounds'][key]-source['bounds'][key]-offset)>.00011:_fail('requested offset differs')
        for key in ('width','height'):
            if abs(child['bounds'][key]-source['bounds'][key])>.00011:_fail('copied dimensions differ')
        if op.get('name') and child['name']!=op['name']:_fail('requested name differs')


def _check_links(permissions, proofs, previous, current):
    for sid,fields in permissions.items():
        if sid not in previous or sid not in current:continue
        child=current[sid];relation=child.get('clone',{})
        parent=relation.get('parent_id')
        if parent is None:continue
        proof=proofs.get(sid)
        if proof is None:_fail('linked property proof missing')
        _assert_same(proof['parent_id'],parent,'readback proof belongs to another master')
        _assert_same(proof['child_id'],sid,'readback proof belongs to another clone')
        # Every non-coordinate field is also bound to the final page snapshot.
        for key,value in proof['at_source'].items():
            if key not in GEOMETRY:_assert_same(child.get(key),value,'final readback proof is stale: '+key)
        for flag,paint_fields in PAINT.items():
            if not fields.intersection(paint_fields) or not relation['links'][flag]:continue
            paint='fill' if flag=='FillLinked' else 'outline'
            _assert_same(child.get(paint),current[parent].get(paint),'linked '+paint+' differs from master')
            _assert_same(child.get('native_styles',{}).get(paint),proof['source_native_styles'].get(paint),
                'complete linked '+paint+' style differs from master')
        if fields.intersection(GEOMETRY) and relation['links']['ShapeLinked'] and relation['links']['TransformLinked']:
            for key in GEOMETRY:
                _assert_same(proof['at_source'].get(key),current[parent].get(key),'linked geometry differs: '+key)


def clone_patch_permissions(previous,current,operations,results):
    permissions={};proofs={};creations={}
    def allow(sid,fields):permissions.setdefault(sid,set()).update(fields)
    for op,row in zip(operations,results):
        sid=row.get('shape_id');kind=op['op']
        for proof in row.get('clone_proofs',[]):proofs[proof['child_id']]=proof
        if kind=='shape.create_clone':
            parent=row['source_id'];creations[sid]=(op,row)
            if parent not in previous or sid not in current or sid in previous:_fail('creation identities differ')
            old=previous[parent].get('clone',{'parent_id':None,'child_ids':[],'links':None})
            wanted={**old,'child_ids':[*old['child_ids'],sid]}
            _assert_same(current[parent].get('clone'),wanted,'master child list differs after creation')
            _assert_same(current[sid].get('clone'),{'parent_id':parent,'child_ids':[],
                'links':{native:True for _,native in CLONE_LINK_FLAGS}},'new relationship differs')
            allow(parent,{'clone'})
        if sid not in previous or sid not in current:continue
        relation=previous[sid].get('clone',{})
        if relation.get('parent_id') is not None:
            _child_links(op, sid, relation, current[sid].get('clone', {}), allow)
        for child_id in relation.get('child_ids',[]):
            child=previous.get(child_id)
            if child is None:continue
            flags=child.get('clone',{}).get('links',{})
            if kind.startswith('fill.') and flags.get('FillLinked'):allow(child_id,PAINT['FillLinked'])
            if kind=='outline.set' and flags.get('OutlineLinked'):allow(child_id,PAINT['OutlineLinked'])
            if kind in GEOMETRY_OPS and flags.get('ShapeLinked') and flags.get('TransformLinked'):
                allow(child_id,GEOMETRY)
    _check_creations(creations, proofs, previous, current)
    _check_links(permissions, proofs, previous, current)
    return permissions
