"""Effective bitmap density from the full native image frame, before cropping."""
import math


def resolution_from_points(points, pixel_width, pixel_height):
    if (len(points)!=4 or any(len(p)!=2 or any(isinstance(v,bool) or not isinstance(v,(int,float))
            or not math.isfinite(v) for v in p) for p in points)
            or any(isinstance(v,bool) or not isinstance(v,int) or v<=0 for v in (pixel_width,pixel_height))):
        raise ValueError('Bitmap density needs four finite frame corners and positive pixel dimensions')
    a,b,c,d=points
    u=[b[i]-a[i] for i in (0,1)]
    v=[d[i]-a[i] for i in (0,1)]
    width,height=math.hypot(*u),math.hypot(*v)
    if (width<=0 or height<=0 or abs(u[0]*v[1]-u[1]*v[0])<=1e-10
            or any(abs(c[i]-b[i]-d[i]+a[i])>0.00011 for i in (0,1))):
        raise ValueError('Bitmap source frame is degenerate or not affine')
    return {'dpi_x':round(pixel_width*25.4/width,5),'dpi_y':round(pixel_height*25.4/height,5),
            'width_mm':round(width,5),'height_mm':round(height,5),
            'measurement':'native_full_bitmap_frame_vectors'}


def native_bitmap_resolution(shape, factor, pixel_width, pixel_height):
    elements=list(shape.Bitmap.BoundingBoxPath.GetCurveInfo())
    if (len(elements)!=5 or int(elements[0].ElementType)!=0
            or any(int(e.ElementType)!=1 for e in elements[1:]) or not int(elements[-1].Flags)&8):
        raise ValueError('Native full bitmap frame is not a closed four-edge image grid')
    points=[(float(e.PositionX)*factor,float(e.PositionY)*factor) for e in elements]
    if math.dist(points[0],points[-1])>0.00011:
        raise ValueError('Native full bitmap frame does not close')
    return resolution_from_points(points[:4],pixel_width,pixel_height)
