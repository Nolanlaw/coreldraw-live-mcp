"""Effective bitmap density from the full native image frame, before cropping."""
import math


def effective_min_dpi_from_axes(axis_x_mm_per_px, axis_y_mm_per_px):
    """Minimum sampling density over all directions of an affine pixel grid."""
    axes = (axis_x_mm_per_px, axis_y_mm_per_px)
    if any(not hasattr(axis, "__len__") or len(axis) != 2
           or any(isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x) for x in axis)
           for axis in axes):
        raise ValueError("Expected two finite 2D pixel axes")
    (a, c), (b, d) = axes
    if a * d == b * c:
        raise ValueError("Degenerate bitmap pixel axes")
    # Closed form of the largest singular value of the 2x2 Jacobian.
    sigma_max = (math.hypot(a + d, b - c) + math.hypot(a - d, b + c)) / 2
    return 25.4 / sigma_max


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
    minimum = effective_min_dpi_from_axes([x / pixel_width for x in u], [y / pixel_height for y in v])
    return {'dpi_x':round(pixel_width*25.4/width,5),'dpi_y':round(pixel_height*25.4/height,5),
            'effective_min_dpi':round(minimum,5),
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
