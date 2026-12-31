"""Narrow native geometry edits and independent local preservation checks."""
from __future__ import annotations
import math

NODE_TYPES={'cusp':0,'smooth':1,'symmetric':2,'symmetrical':2}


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


def _verify_tangents(path, index, kind):
    segments = path['segments']
    if not kind or not segments or (not path['closed'] and index in (0, len(segments))):
        return
    incoming, outgoing = segments[index - 1], segments[index]
    if incoming['type'] != 1 or outgoing['type'] != 1:
        return
    x, y = path['nodes'][index]
    a, b = incoming.get('EndingControlPoint'), outgoing.get('StartingControlPoint')
    if a is None or b is None:
        raise RuntimeError('READBACK_FAILED: missing cubic tangent')
    ux, uy, vx, vy = x - a[0], y - a[1], b[0] - x, b[1] - y
    u, v = math.hypot(ux, uy), math.hypot(vx, vy)
    if not math.isfinite(u + v):
        raise RuntimeError('READBACK_FAILED: nonfinite cubic tangent')
    if min(u, v) > 1e-5 and (abs(ux * vy - uy * vx) > 1e-5 * u * v or ux * vx + uy * vy <= 0):
        raise RuntimeError('READBACK_FAILED: discontinuous smooth node tangents')
    if kind == 2 and abs(u - v) > 2e-5:
        raise RuntimeError('READBACK_FAILED: unequal symmetric handle lengths')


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
    if op['op'] == 'curve.node_set_type':
        _verify_tangents(after[pi], ni, NODE_TYPES[op['node_type']])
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


def _requested_curve(paths):
    result = []
    for path in paths:
        nodes, segments = [path['start']], []
        for seg in path['segments']:
            nodes.append(seg['end'])
            segments.append({'type': 0} if seg['kind'] == 'line' else
                            {'type': 1, 'StartingControlPoint': seg['c1'], 'EndingControlPoint': seg['c2']})
        closed = path.get('closed', False)
        if closed:
            if tuple(nodes[-1]) == tuple(nodes[0]):
                nodes.pop()
            else:
                segments.append({'type': 0})
        result.append({'closed': closed, 'nodes': nodes, 'segments': segments})
    return result


def _curve_matches(expected, actual, *, reflection=False):
    if isinstance(actual, dict):
        actual = actual.get('subpaths')
    if not isinstance(actual, list) or len(actual) != len(expected):
        return False
    for old, new in zip(expected, actual):
        if not isinstance(new, dict) or old.get('closed', False) != new.get('closed', False):
            return False
        if reflection and old.get('segments') and new.get('segments'):
            from core.node_topology import _edges, _cyclic_equal, _reversed_edges
            # A symmetric shape can retain its original start and winding.
            edges, mirrored = _edges(new), _edges(old)
            reverse = _reversed_edges(mirrored)
            if old.get('closed'):
                if _cyclic_equal(mirrored, edges) or _cyclic_equal(reverse, edges):
                    continue
            elif reverse == edges:
                continue
        if (len(old['nodes']) != len(new.get('nodes', ()))
                or any(not math.dist(a, b) <= .00011 for a, b in zip(old['nodes'], new['nodes']))):
            return False
        if 'segments' not in new and all(s['type'] == 0 for s in old.get('segments', ())):
            continue
        if len(old.get('segments', ())) != len(new.get('segments', ())):
            return False
        for a, b in zip(old.get('segments', ()), new.get('segments', ())):
            if a['type'] != b.get('type'):
                return False
            if a['type'] == 1 and any(k not in b or not math.dist(a[k], b[k]) <= .00011
                                      for k in ('StartingControlPoint', 'EndingControlPoint')):
                return False
    return True


def _transform_curve(paths, transform):
    for path in paths:
        path['nodes'] = [transform(*p) for p in path['nodes']]
        for seg in path.get('segments', ()):
            for key in ('StartingControlPoint', 'EndingControlPoint'):
                if key in seg:
                    seg[key] = transform(*seg[key])


def _curve_box(paths):
    """Use exact cubic extrema for the bounds of an assigned path."""
    points = []
    for path in paths:
        nodes = path['nodes']
        points.extend(nodes)
        for i, segment in enumerate(path.get('segments', ())):
            if segment['type'] != 1:
                continue
            controls = (nodes[i], segment['StartingControlPoint'], segment['EndingControlPoint'],
                        nodes[(i + 1) % len(nodes)])
            for p, q, r, s in zip(*controls):
                a, b, c = -p + 3*q - 3*r + s, 2*(p - 2*q + r), q - p
                d = b*b - 4*a*c
                if d < 0:
                    continue
                roots = ((-b - math.sqrt(d))/(2*a), (-b + math.sqrt(d))/(2*a)) if a else ((-c/b,) if b else ())
                for t in roots:
                    if 0 < t < 1:
                        u = 1 - t
                        points.append(tuple(u**3*x + 3*u*u*t*y + 3*u*t*t*z + t**3*w
                                            for x, y, z, w in zip(*controls)))
    x, y = zip(*points)
    return dict(x=min(x), y=min(y), width=max(x)-min(x), height=max(y)-min(y))


def signed_area(points):
    """Signed polygon area in the supplied coordinates (positive for CCW in y-up)."""
    if len(points) < 3:
        return 0.0
    x, y = points[0]
    return math.fsum((a[0]-x) * (b[1]-y) - (b[0]-x) * (a[1]-y)
                     for a, b in zip(points, points[1:])) / 2


def _polygonal_region(paths):
    """Combine simple closed linear rings using even-odd containment."""
    from shapely.geometry import Polygon
    result = Polygon()
    for path in paths:
        if isinstance(path, dict):
            if not path.get('closed') or any(s['type'] != 0 for s in path['segments']):
                raise ValueError('Boolean verification requires closed linear subpaths')
            path = path['nodes']
        ring = Polygon(path)
        if not ring.is_valid or not ring.area:
            raise ValueError('Invalid polygon ring')
        result = result.symmetric_difference(ring)
    return result


def verify_boolean_geometry(source, target, result, mode, tolerance=1e-5):
    """Compare polygonal readback against an independent GEOS overlay in mm."""
    a, b, actual = map(_polygonal_region, (source, target, result))
    expected = {'union': lambda: a.union(b), 'intersect': lambda: a.intersection(b),
                'subtract': lambda: b.difference(a)}[mode]()

    def topology(region):
        parts = list(region.geoms) if region.geom_type == 'MultiPolygon' else [region]
        if region.is_empty:
            return 0, 0
        if any(p.geom_type != 'Polygon' for p in parts):
            raise ValueError('Expected a polygonal Boolean result')
        return len(parts), sum(len(p.interiors) for p in parts)

    counts = topology(actual)
    if (counts != topology(expected) or (not expected.is_empty and (
            max(abs(u - v) for u, v in zip(actual.bounds, expected.bounds)) > tolerance or
            actual.boundary.hausdorff_distance(expected.boundary) > tolerance or
            actual.symmetric_difference(expected).area > tolerance * expected.length))):
        raise RuntimeError('READBACK_FAILED: Boolean topology, bounds or boundary differs')
    areas = [signed_area(p['nodes'] if isinstance(p, dict) else p) for p in result]
    return {'area': actual.area, 'signed_areas': areas, 'orientation': [1 if v > 0 else -1 for v in areas],
            'components': counts[0], 'holes': counts[1], 'bounds': actual.bounds}
