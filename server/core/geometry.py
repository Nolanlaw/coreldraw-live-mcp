"""Narrow native geometry edits and independent local preservation checks."""
from __future__ import annotations

NODE_TYPES={'cusp':0,'smooth':1,'symmetric':2}


def native_curve(doc,geo,paths):
    curve=doc.Application.CreateCurve(doc)
    for path in paths:
        sub=curve.CreateSubPath(*geo.point(*path['start']))
        for segment in path['segments']:
            end=geo.point(*segment['end'])
            if segment['kind']=='line':sub.AppendLineSegment(*end)
            else:sub.AppendCurveSegment2(*end,*geo.point(*segment['c1']),*geo.point(*segment['c2']))
        sub.Closed=path['closed']
    return curve


def resolve_node(shape,op):
    paths=shape.Curve.SubPaths
    if op['subpath_index']>int(paths.Count):raise ValueError('subpath_index exceeds native subpath count')
    path=paths(op['subpath_index'])
    if op['node_index']>int(path.Nodes.Count):raise ValueError('node_index exceeds native node count')
    return path.Nodes(op['node_index'])


def node_edit_state(shape,geo,read_curve):
    state=read_curve(shape,geo)
    for item,path in zip(state,shape.Curve.SubPaths):
        if 'node_info' not in item:item['node_info']=[{'index':int(n.Index),'type':int(n.Type)} for n in path.Nodes]
    return state


def verify_node_edit(before,after,op):
    """Allow only the chosen node and adjacent handles at snapshot precision."""
    pi,ni=op['subpath_index']-1,op['node_index']-1
    if len(before)!=len(after):raise RuntimeError('PRESERVATION_FAILED: local edit changed subpath count')
    protected_nodes=protected_segments=0
    for i,(old,new) in enumerate(zip(before,after)):
        if i!=pi:
            if old!=new:raise RuntimeError('PRESERVATION_FAILED: unselected subpath changed')
            protected_nodes+=len(old['nodes']);protected_segments+=len(old['segments']);continue
        if old['closed']!=new['closed'] or len(old['nodes'])!=len(new['nodes']) or len(old['segments'])!=len(new['segments']):
            raise RuntimeError('PRESERVATION_FAILED: local node edit changed topology')
        adjacent={ni-1,ni}
        if old['closed']:adjacent={n%len(old['segments']) for n in adjacent}
        for j,(old_point,new_point) in enumerate(zip(old['nodes'],new['nodes'])):
            if j!=ni or op['op']=='curve.node_set_type':
                if any(abs(a-b)>0.00001 for a,b in zip(old_point,new_point)):
                    raise RuntimeError('PRESERVATION_FAILED: unrequested node position changed')
            if j!=ni:protected_nodes+=1
            old_info,new_info=old['node_info'][j],new['node_info'][j]
            expected={**old_info}
            if j==ni and op['op']=='curve.node_set_type':expected['type']=NODE_TYPES[op['node_type']]
            if new_info!=expected:
                code='READBACK_FAILED' if j==ni else 'PRESERVATION_FAILED'
                raise RuntimeError(code+': node type/identity differs')
        for j,(old_segment,new_segment) in enumerate(zip(old['segments'],new['segments'])):
            if j not in adjacent:
                if old_segment!=new_segment:raise RuntimeError('PRESERVATION_FAILED: nonadjacent segment changed')
                protected_segments+=1
            elif op['op']=='curve.node_move' and old_segment['type']!=new_segment['type']:
                raise RuntimeError('PRESERVATION_FAILED: moving a node changed segment type')
    actual=after[pi]['nodes'][ni]
    if op['op']=='curve.node_move' and any(abs(a-op[k])>0.001 for a,k in zip(actual,('x','y'))):
        raise RuntimeError('READBACK_FAILED: native node did not reach requested point')
    return {'subpath_index':pi+1,'node_index':ni+1,'position_mm':actual,
            'node_type':after[pi]['node_info'][ni]['type'],
            'protected_nodes_verified':protected_nodes,'protected_segments_verified':protected_segments}


def apply_node_edit(shape,op,geo,read_curve):
    node=resolve_node(shape,op)
    before=node_edit_state(shape,geo,read_curve)
    if op['op']=='curve.node_move':node.SetPosition(*geo.point(op['x'],op['y']))
    else:node.Type=NODE_TYPES[op['node_type']]
    return verify_node_edit(before,node_edit_state(shape,geo,read_curve),op)


def ellipse_parameters(shape,geo):
    ellipse=shape.Ellipse
    x,y=geo.public_point(ellipse.CenterX,ellipse.CenterY)
    return {'kind':'ellipse','type':int(ellipse.Type),
            'center_mm':{'x':round(x,5),'y':round(y,5)},
            'radius_x_mm':round(float(ellipse.HRadius)*geo.factor,5),
            'radius_y_mm':round(float(ellipse.VRadius)*geo.factor,5),
            'start_angle_degrees':round(float(ellipse.StartAngle),5),
            'end_angle_degrees':round(float(ellipse.EndAngle),5),
            'clockwise':bool(ellipse.Clockwise)}


def verify_created_arc(actual,op):
    b=op['ellipse_bounds']
    expected={'type':1 if op['op']=='shape.create_arc' else 2,
              'radius_x_mm':b['width']/2,'radius_y_mm':b['height']/2,
              'start_angle_degrees':op['start_angle_degrees']%360,
              'end_angle_degrees':op['end_angle_degrees']%360,'clockwise':op['clockwise']}
    if actual.get('kind')!='ellipse':raise RuntimeError('READBACK_FAILED: expected a native ellipse arc/pie')
    # Corel 2019 exchanges both angles to normalize a clockwise sweep. Keep
    # native values visible and verify the equivalent swept arc/sector.
    if actual.get('clockwise')!=expected['clockwise']:
        expected['start_angle_degrees'],expected['end_angle_degrees']=expected['end_angle_degrees'],expected['start_angle_degrees']
        expected['clockwise']=not expected['clockwise']
    if any(abs(float(actual.get(k,float('inf')))-float(v))>0.001 for k,v in expected.items()):
        raise RuntimeError(f'READBACK_FAILED: native ellipse parameters differ: expected {expected}, actual {actual}')
    center=actual.get('center_mm',{})
    if any(abs(center.get(k,float('inf'))-v)>0.001 for k,v in
           {'x':b['x']+b['width']/2,'y':b['y']+b['height']/2}.items()):
        raise RuntimeError('READBACK_FAILED: native ellipse frame center differs')
