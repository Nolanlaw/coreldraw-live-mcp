"""Verify native line/cubic corner trims independently of the COM operation.

Reuse fontTools for roots, de Casteljau splits and true arc length. Coordinates
read from v21 use a 0.0001 mm grid; splitting can amplify that rounding slightly.
Corel's native fillet is a cubic approximation. Its measured circle and the
whole connector's radial bound are reported separately from the requested size.
"""
from __future__ import annotations
import math
from fontTools.misc.bezierTools import calcCubicArcLength, solveCubic, splitCubicAtT

# Millimetres. Native gold residuals: trim <.00005, controls <.00018,
# chamfer arc length <.00075, intersection radius <.001. Preserve untouched
# coordinates at the existing .00001 bound; do not apply these to other edits.
SPLIT_CONTROL_TOL=.0003
CURVE_TRIM_TOL=.00005
CHAMFER_DIST_TOL=.002
FILLET_RADIUS_TOL=.002


def _distance(a,b):return math.hypot(a[0]-b[0],a[1]-b[1])
def _minus(a,b):return a[0]-b[0],a[1]-b[1]
def _cross(a,b):return a[0]*b[1]-a[1]*b[0]
def _close(a,b,tol=.00001):return _distance(a,b)<=tol


def _unit(v):
    length=math.hypot(*v)
    if length<1e-9:raise RuntimeError('GEOMETRY_FAILED: degenerate tangent')
    return v[0]/length,v[1]/length


def _point(points,t):
    u=1-t
    return tuple(u**3*points[0][k]+3*u*u*t*points[1][k]+3*u*t*t*points[2][k]+t**3*points[3][k] for k in (0,1))


def _derivative(points,t):
    u=1-t
    return tuple(3*u*u*(points[1][k]-points[0][k])+6*u*t*(points[2][k]-points[1][k])+3*t*t*(points[3][k]-points[2][k]) for k in (0,1))


def _trim_parameter(points,target):
    # Both axes supply roots, including curves whose endpoints coincide.
    candidates=[]
    for axis in (0,1):
        p0,p1,p2,p3=(p[axis] for p in points)
        candidates.extend(t for t in solveCubic(-p0+3*p1-3*p2+p3,3*p0-6*p1+3*p2,-3*p0+3*p1,p0-target[axis]) if 0<=t<=1)
    if not candidates:raise RuntimeError('GEOMETRY_FAILED: no incident curve trim parameter')
    t=min(candidates,key=lambda t:_distance(_point(points,t),target))
    # Project the rounded native point onto its actual cubic, not one axis.
    for _ in range(8):
        point=_point(points,t);v=_derivative(points,t)
        acceleration=tuple(6*(1-t)*(points[2][k]-2*points[1][k]+points[0][k])+6*t*(points[3][k]-2*points[2][k]+points[1][k]) for k in (0,1))
        residual=_minus(point,target)
        denominator=sum(v[k]*v[k]+residual[k]*acceleration[k] for k in (0,1))
        if abs(denominator)<1e-18:break
        delta=sum(residual[k]*v[k] for k in (0,1))/denominator
        t=max(0,min(1,t-delta))
        if abs(delta)<1e-12:break
    if not 0<t<1 or _distance(_point(points,t),target)>CURVE_TRIM_TOL:
        raise RuntimeError('GEOMETRY_FAILED: trim point does not lie on the incident curve')
    return t


def _incident(start,corner,segment,trim,edited,*,incoming,line_tolerance):
    """Exact retained cubic prefix/suffix, removed arc length and source tangent."""
    side='incoming' if incoming else 'outgoing'
    if segment['type']!=edited['type']:raise RuntimeError(f'GEOMETRY_FAILED: trimmed {side} segment type changed')
    if segment['type']==0:
        direction=_minus(corner,start)
        length=math.hypot(*direction)
        if length<1e-9:raise RuntimeError(f'GEOMETRY_FAILED: degenerate {side} leg')
        unit=_unit(direction)
        t=sum((trim[k]-start[k])*unit[k] for k in (0,1))/length
        projected=tuple(start[k]+t*direction[k] for k in (0,1))
        if not 0<t<1 or not _close(trim,projected,line_tolerance):
            raise RuntimeError(f'GEOMETRY_FAILED: {side} trim extends or leaves its source leg')
        return (length*(1-t) if incoming else length*t),unit,None
    points=(start,segment['StartingControlPoint'],segment['EndingControlPoint'],corner)
    t=_trim_parameter(points,trim)
    prefix,suffix=splitCubicAtT(*points,t)
    retained,removed=(prefix,suffix) if incoming else (suffix,prefix)
    for index,key in ((1,'StartingControlPoint'),(2,'EndingControlPoint')):
        if not _close(edited[key],retained[index],SPLIT_CONTROL_TOL):
            raise RuntimeError(f'GEOMETRY_FAILED: {side} trimmed curve {key} mismatch')
    return calcCubicArcLength(*removed,tolerance=.00001),_unit(_derivative(points,t)),t


def _rotate(sub,index):
    return {**sub,**{key:sub[key][index:]+sub[key][:index] for key in ('nodes','segments','node_info') if key in sub}}


def _canonical_corner(old,new,ni):
    if old['closed']!=new['closed']:raise RuntimeError('GEOMETRY_FAILED: corner changed closure')
    n=len(old['nodes'])
    if ni<0 or ni>=n:raise RuntimeError(f'TOPOLOGY_FAILED: node index {ni} out of range')
    if not old['closed'] and ni in (0,n-1):
        raise RuntimeError('TOPOLOGY_FAILED: cannot corner an endpoint of an open path')
    for sub in (old,new):
        if len(sub['segments'])!=len(sub['nodes'])-(not sub['closed']):
            raise RuntimeError('TOPOLOGY_FAILED: inconsistent native path structure')
        if any(segment['type'] not in (0,1) for segment in sub['segments']):
            raise RuntimeError('TOPOLOGY_FAILED: unsupported incident segment type')
        if 'node_info' in sub and len(sub['node_info'])!=len(sub['nodes']):
            raise RuntimeError('TOPOLOGY_FAILED: incomplete native node metadata')
    if old['closed']:
        # Canonical start is the untouched node immediately before the corner.
        # This also handles multiple connector spans crossing native closure.
        anchor=(ni-1)%n
        matches=[i for i,node in enumerate(new['nodes']) if _close(node,old['nodes'][anchor])]
        if len(matches)!=1:raise RuntimeError('TOPOLOGY_FAILED: ambiguous preserved corner anchor')
        old,new,ni=_rotate(old,anchor),_rotate(new,matches[0]),1
    added=len(new['nodes'])-n
    if added<1:raise RuntimeError('TOPOLOGY_FAILED: corner must add at least one node')
    for k in range(n):
        if k==ni:continue
        target=k if k<ni else k+added
        if not _close(old['nodes'][k],new['nodes'][target]):
            raise RuntimeError(f'PRESERVATION_FAILED: node {k} prior to corner changed position' if k<ni else f'PRESERVATION_FAILED: node {k} after corner changed position')
        if 'node_info' in old and ('node_info' not in new or old['node_info'][k]['type']!=new['node_info'][target]['type']):
            raise RuntimeError('PRESERVATION_FAILED: unmodified neighbor node type changed')
    for k,segment in enumerate(old['segments']):
        if k in (ni-1,ni):continue
        actual=new['segments'][k if k<ni else k+added]
        if segment.keys()!=actual.keys() or segment['type']!=actual['type'] or any(not _close(segment[key],actual[key]) for key in segment if key!='type'):
            raise RuntimeError(f'PRESERVATION_FAILED: non-adjacent segment {k} corrupted')
    return old,new,ni,added


def _tangent(vector,unit,*,straight=False):
    length=math.hypot(*vector)
    direction=_unit(vector)
    dot=sum(a*b for a,b in zip(direction,unit))
    # Express grid rounding as an angle bound for each actual handle length.
    angular_bound=.00002/length if straight else .0002+SPLIT_CONTROL_TOL/length
    if dot<=0 or abs(_cross(direction,unit))>angular_bound:
        raise RuntimeError('GEOMETRY_FAILED: fillet control is not tangent to its incident curve')
    return dot


def _split_scalar(coefficients):
    levels=[coefficients]
    while len(levels[-1])>1:levels.append([(a+b)/2 for a,b in zip(levels[-1],levels[-1][1:])])
    return [level[0] for level in levels],[level[-1] for level in reversed(levels)]


def _radial_bound(points,center,radius,allowed):
    """Bound the whole cubic's degree-six squared radius in Bernstein form."""
    relative=[_minus(point,center) for point in points]
    coefficients=[sum(math.comb(3,i)*math.comb(3,k-i)/math.comb(6,k)*sum(relative[i][a]*relative[k-i][a] for a in (0,1))
                      for i in range(max(0,k-3),min(3,k)+1)) for k in range(7)]
    low,high=max(0,radius-allowed)**2,(radius+allowed)**2
    pending=[(coefficients,0)]
    bound=0
    while pending:
        values,depth=pending.pop()
        minimum,maximum=min(values),max(values)
        if minimum>=low and maximum<=high:
            bound=max(bound,math.sqrt(maximum)-radius,radius-math.sqrt(max(0,minimum)))
        elif values[0]<low or values[0]>high or values[-1]<low or values[-1]>high or depth>=16:
            raise RuntimeError('GEOMETRY_FAILED: fillet curve differs from its requested circle')
        else:
            left,right=_split_scalar(values)
            pending.extend(((left,depth+1),(right,depth+1)))
    return bound


def verify_curved_corner(old_subpath,new_subpath,node_index_zero,operation):
    op=operation.get('op','')
    if op not in {'curve.node_fillet','node_fillet','curve.node_chamfer','node_chamfer'}:
        raise RuntimeError(f"UNSUPPORTED_OPERATION: unknown operation '{op}'")
    old,new,ni,added=_canonical_corner(old_subpath,new_subpath,node_index_zero)
    n=len(old['nodes'])
    corner=old['nodes'][ni]
    cin,cout=new['nodes'][ni],new['nodes'][ni+added]
    straight=old['segments'][ni-1]['type']==old['segments'][ni]['type']==0
    line_tolerance=.00002 if straight else .00008
    da,tin,ta=_incident(old['nodes'][ni-1],corner,old['segments'][ni-1],cin,new['segments'][ni-1],incoming=True,line_tolerance=line_tolerance)
    db,tout,tb=_incident(corner,old['nodes'][(ni+1)%n],old['segments'][ni],cout,new['segments'][ni+added],incoming=False,line_tolerance=line_tolerance)
    if abs(_cross(tin,tout))<1e-6:raise RuntimeError('GEOMETRY_FAILED: degenerate corner angle')
    connector=new['segments'][ni:ni+added]
    nodes=new['nodes'][ni:ni+added+1]
    common={'incoming_trim_t':round(ta,8) if ta is not None else None,'outgoing_trim_t':round(tb,8) if tb is not None else None}
    if 'chamfer' in op:
        ra=float(operation['distance_a_mm']);rb=float(operation.get('distance_b_mm') or ra)
        if ra<=0 or rb<=0:raise RuntimeError('GEOMETRY_FAILED: non-positive chamfer distance')
        for label,actual,wanted in (('A',da,ra),('B',db,rb)):
            if abs(actual-wanted)>(.00002 if straight else CHAMFER_DIST_TOL):
                raise RuntimeError('GEOMETRY_FAILED: chamfer distance mismatch' if straight else f'GEOMETRY_FAILED: chamfer distance {label} mismatch')
        if added!=1 or connector[0]['type']!=0:raise RuntimeError('GEOMETRY_FAILED: chamfer connector is not a straight segment')
        return {'op':'curve.node_chamfer',**common,'requested_distance_a_mm':ra,'requested_distance_b_mm':rb,
                'measured_distance_a_mm':round(da,6),'measured_distance_b_mm':round(db,6),
                'connector_length_mm':round(_distance(cin,cout),6),'connector_type':0}
    radius=float(operation['radius_mm'])
    if radius<=0:raise RuntimeError('GEOMETRY_FAILED: non-positive fillet radius')
    for index,segment in enumerate(connector):
        if segment['type']!=1:raise RuntimeError(f'GEOMETRY_FAILED: fillet connector segment {index+1} lacks cubic arc')
    # Intersect the two actual normals; do not echo the requested radius.
    na,nb=(-tin[1],tin[0]),(-tout[1],tout[0])
    delta=_minus(cout,cin);denominator=_cross(na,nb)
    radius_a=_cross(delta,nb)/denominator;radius_b=_cross(delta,na)/denominator
    radius_tolerance=.00002 if straight else FILLET_RADIUS_TOL
    if radius_a*radius_b<=0 or max(abs(abs(radius_a)-radius),abs(abs(radius_b)-radius))>radius_tolerance:
        raise RuntimeError('GEOMETRY_FAILED: fillet radius mismatch')
    center=tuple(cin[k]+radius_a*na[k] for k in (0,1))
    measured_radius=(abs(radius_a)+abs(radius_b))/2
    # Endpoint tangents plus every intermediate join retain forward direction.
    first_dot=_tangent(_minus(connector[0]['StartingControlPoint'],cin),tin,straight=straight)
    last_dot=_tangent(_minus(cout,connector[-1]['EndingControlPoint']),tout,straight=straight)
    for i in range(1,added):
        _tangent(_minus(connector[i]['StartingControlPoint'],nodes[i]),_unit(_minus(nodes[i],connector[i-1]['EndingControlPoint'])))
    # Existing v21 gold uses a less exact circular approximation than the
    # textbook quarter-circle cubic. Keep that representation limit explicit.
    allowed=max(.00003,radius*.001) if straight else max(.0005,radius*.005)
    sampled=bound=0
    for i,segment in enumerate(connector):
        points=(nodes[i],segment['StartingControlPoint'],segment['EndingControlPoint'],nodes[i+1])
        bound=max(bound,_radial_bound(points,center,radius,allowed))
        sampled=max(sampled,max(abs(_distance(_point(points,j/64),center)-radius) for j in range(65)))
    return {'op':'curve.node_fillet',**common,'requested_radius_mm':radius,'measured_radius_mm':round(measured_radius,6),
            'incoming_normal_radius_mm':round(abs(radius_a),6),'outgoing_normal_radius_mm':round(abs(radius_b),6),
            'max_sampled_radial_error_mm':round(sampled,6),'radial_bound_mm':round(bound,6),
            'radial_bound_method':'degree_six_Bernstein_subdivision','radial_sample_count':added*65,
            'center_offset_error_mm':round(_distance(tuple(cin[k]+math.copysign(radius,radius_a)*na[k] for k in (0,1)),tuple(cout[k]+math.copysign(radius,radius_b)*nb[k] for k in (0,1))),6),
            'fillet_center':[round(v,4) for v in center],'connector_segment_count':added,
            'representation':'native_cubic_approximation','incoming_trim_distance_mm':round(da,6),'outgoing_trim_distance_mm':round(db,6),
            'tangent_alignment_in':round(first_dot,6),'tangent_alignment_out':round(last_dot,6)}
