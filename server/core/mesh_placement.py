"""Complete affine placement at the same 1e-5 mm precision as curve snapshots.

The Mesh payload retains its intrinsic frame across object transformations.
Read the actual source matrix too. Its linear frame plus the actual page-space
center determine placement independently of the internal drawing-origin shift.
"""
import math
from fontTools.misc.bezierTools import calcCubicBounds


def mesh_placement(mesh,matrix,center_mm,rotation_center_mm):
    if len(matrix)!=6 or not all(math.isfinite(v) for v in (*matrix,*center_mm,*rotation_center_mm)):
        raise ValueError('MESH_PLACEMENT_FAILED: invalid native affine matrix')
    a,b,c,d=matrix[:4]
    if abs(a*d-b*c)<1e-12:raise ValueError('MESH_PLACEMENT_FAILED: singular native affine matrix')
    rows,columns=mesh['splines']['rows'],mesh['splines']['columns']
    points=[point for spline in (*rows,*columns) for point in spline['points_native']]
    local=lambda point:(point[0]/10000,point[1]/10000)
    transform=lambda point:(a*point[0]+b*point[1],c*point[0]+d*point[1])
    boxes=[]
    for spline in (rows[0],rows[-1],columns[0],columns[-1]):
        vertices=[transform(local(point)) for point in spline['points_native']]
        for index in range(0,len(vertices)-1,3):boxes.append(calcCubicBounds(*vertices[index:index+4]))
    left,bottom=min(box[0] for box in boxes),min(box[1] for box in boxes)
    right,top=max(box[2] for box in boxes),max(box[3] for box in boxes)
    mid=((left+right)/2,(bottom+top)/2)
    xmin,xmax=min(point[0] for point in points)/10000,max(point[0] for point in points)/10000
    ymin,ymax=min(point[1] for point in points)/10000,max(point[1] for point in points)/10000
    if xmin==xmax or ymin==ymax:raise ValueError('MESH_PLACEMENT_FAILED: degenerate Mesh frame')
    basis=[[xmin,ymin],[xmax,ymin],[xmin,ymax]]
    page=[]
    for point in basis:
        x,y=transform(point)
        page.append([round(center_mm[0]+x-mid[0],5),round(center_mm[1]-y+mid[1],5)])
    return {'coordinate_space':'page_top_left','precision_mm':.00001,'basis_local_mm':basis,
            'basis_page_mm':page,'rotation_center_mm':[round(v,5) for v in rotation_center_mm]}


def read_mesh_placement(shape,mesh,geo):
    center=geo.public_point(float(shape.CenterX),float(shape.CenterY))
    pivot=geo.public_point(float(shape.RotationCenterX),float(shape.RotationCenterY))
    return mesh_placement(mesh,list(shape.GetMatrix()),center,pivot)


MESH_AFFINE_OPS=frozenset({'shape.move','shape.resize','shape.set_bounds','shape.rotate','shape.flip','shape.skew'})
_PARAMETERS={'shape.move':('x','y'),'shape.resize':('width','height'),'shape.set_bounds':('bounds',),
    'shape.rotate':('angle_degrees',),'shape.flip':('axis',),'shape.skew':('angle_x','angle_y')}


def mesh_affine_parameters(op):
    return {'op':op['op'],**{key:op.get(key,0) for key in _PARAMETERS[op['op']]}}


def verify_mesh_affine(before,after,op,reference_point):
    """Check three independent frame points against the requested native affine."""
    kind=op['op'];box=before['bounds'];old=before['mesh_placement'];new=after['mesh_placement']
    if old['basis_local_mm']!=new['basis_local_mm']:
        raise RuntimeError('MESH_TRANSFORM_FAILED: intrinsic coordinate frame changed')
    x,y,w,h=(box[key] for key in ('x','y','width','height'))
    if kind=='shape.move':
        transform=lambda px,py:(px+op['x']-x,py+op['y']-y)
    elif kind in {'shape.resize','shape.set_bounds'}:
        wanted=op['bounds'] if kind=='shape.set_bounds' else {**box,'width':op['width'],'height':op['height']}
        sx,sy=wanted['width']/w,wanted['height']/h
        transform=lambda px,py:(wanted['x']+(px-x)*sx,wanted['y']+(py-y)*sy)
    elif kind=='shape.rotate':
        angle=math.radians(op['angle_degrees']-before['rotation_degrees']);c,s=math.cos(angle),math.sin(angle)
        cx,cy=old['rotation_center_mm']
        transform=lambda px,py:(cx+c*(px-cx)+s*(py-cy),cy-s*(px-cx)+c*(py-cy))
    elif kind=='shape.flip':
        cx,cy=x+w/2,y+h/2
        ax=-1 if op['axis'] in {'horizontal','both'} else 1
        ay=-1 if op['axis'] in {'vertical','both'} else 1
        transform=lambda px,py:(cx+ax*(px-cx),cy+ay*(py-cy))
    elif kind=='shape.skew':
        offsets={1:(1,0),2:(.5,0),3:(0,0),4:(0,.5),5:(0,1),6:(.5,1),7:(1,1),8:(1,.5),9:(.5,.5)}
        if reference_point not in offsets:raise RuntimeError('MESH_TRANSFORM_FAILED: unknown native reference point')
        u,v=offsets[reference_point];cx,cy=x+w*u,y+h*v
        sx,sy=math.tan(math.radians(op.get('angle_x',0))),math.tan(math.radians(op.get('angle_y',0)))
        transform=lambda px,py:(px+sx*(py-cy),py-sy*(px-cx))
    else:raise ValueError('Not a native Mesh affine operation')
    expected=[transform(*point) for point in old['basis_page_mm']]
    maximum=max(math.dist(a,b) for a,b in zip(expected,new['basis_page_mm']))
    # Native positions are on a0.0001mm grid; reading keeps0.00001mm precision.
    if maximum>.00011:
        raise RuntimeError(f'MESH_TRANSFORM_FAILED: requested {kind} frame differs by{maximum:.8f}mm')
    vx,vy=(expected[1][i]-expected[0][i] for i in (0,1))
    expected_angle=math.degrees(math.atan2(-vy,vx))%360
    if 'rotation_degrees' in after:
        angle_error=(after['rotation_degrees']-expected_angle+180)%360-180
        angular_precision=max(.00002,math.degrees(.00003/math.hypot(vx,vy)))
        if abs(angle_error)>angular_precision:
            raise RuntimeError('MESH_TRANSFORM_FAILED: native angle differs from measured affine placement')
    return {'parameters':mesh_affine_parameters(op),'max_basis_error_mm':round(maximum,8),
            'expected_rotation_degrees':round(expected_angle,5),
            'expected_basis_page_mm':[[round(value,5) for value in point] for point in expected]}


def verify_mesh_intrinsic_placement(before,after):
    """Grid/node edits may change local extents, while retaining page placement."""
    old,new=before['mesh_placement'],after['mesh_placement']
    local=old['basis_local_mm'];page=old['basis_page_mm']
    dx=local[1][0]-local[0][0];dy=local[2][1]-local[0][1]
    vx=[(page[1][i]-page[0][i])/dx for i in (0,1)]
    vy=[(page[2][i]-page[0][i])/dy for i in (0,1)]
    expected=[[page[0][i]+vx[i]*(point[0]-local[0][0])+vy[i]*(point[1]-local[0][1]) for i in (0,1)]
              for point in new['basis_local_mm']]
    if any(abs(a-b)>.00011 for actual,wanted in zip(new['basis_page_mm'],expected) for a,b in zip(actual,wanted)):
        raise RuntimeError('MESH_READBACK_FAILED: intrinsic edit changed the object affine placement')
