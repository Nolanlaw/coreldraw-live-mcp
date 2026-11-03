"""Resolve v21 shared-curve coordinates against native page-specific CQL bounds."""
from copy import deepcopy
from fontTools.misc.bezierTools import calcCubicBounds


def curve_bounds(paths):
    boxes=[]
    for path in paths:
        nodes=path['nodes'];segments=path['segments']
        if not nodes:continue
        for i,segment in enumerate(segments):
            start=nodes[i];end=nodes[(i+1)%len(nodes)]
            if int(segment['type'])==0:
                boxes.append((min(start[0],end[0]),min(start[1],end[1]),
                              max(start[0],end[0]),max(start[1],end[1])))
            elif int(segment['type'])==1:
                boxes.append(calcCubicBounds(start,segment['StartingControlPoint'],segment['EndingControlPoint'],end))
            else:raise RuntimeError('MASTER_CURVE_READBACK_FAILED: unsupported native segment type')
    if not boxes:raise RuntimeError('MASTER_CURVE_READBACK_FAILED: no native curve geometry')
    return min(b[0] for b in boxes),min(b[1] for b in boxes),max(b[2] for b in boxes),max(b[3] for b in boxes)


def resolve_master_geometry(item):
    """Retain every node/control/type; reconcile only its cached origin.

    Page.Shapes CQL gives the actual page-projection bounds. v21's shared COM
    Curve proxy can retain another page's origin. Its complete geometry must
    have the same extent before an origin translation is permitted.
    """
    for field in ('curve','display_curve'):
        paths=item.get(field)
        if paths is None:continue
        if not isinstance(paths,list):raise RuntimeError('MASTER_CURVE_READBACK_FAILED: complete native geometry is required')
        left,top,right,bottom=curve_bounds(paths);box=item['bounds']
        if abs(right-left-box['width'])>.00002 or abs(bottom-top-box['height'])>.00002:
            raise RuntimeError('MASTER_CURVE_READBACK_FAILED: native projection extent differs from its complete curve')
        dx,dy=box['x']-left,box['y']-top
        result=deepcopy(paths)
        move=lambda point:type(point)((round(point[0]+dx,5)+0.0,round(point[1]+dy,5)+0.0))
        for path in result:
            path['nodes']=[move(point) for point in path['nodes']]
            for segment in path['segments']:
                for key in ('StartingControlPoint','EndingControlPoint'):
                    if key in segment:segment[key]=move(segment[key])
        item[field]=result
    return item
