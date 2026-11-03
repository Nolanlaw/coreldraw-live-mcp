"""Mesh outer paths and bounds through the existing native Corel curve engine."""
from core.coordinates import PageGeometry
from core.geometry import native_curve


def boundary_paths(mesh):
    matrix = mesh["matrix"]

    def point(xy):
        x, y = xy
        return ((matrix[0] * x + matrix[1] * y + matrix[2]) / 10000,
                -(matrix[3] * x + matrix[4] * y + matrix[5]) / 10000)

    rows, columns = mesh["splines"]["rows"], mesh["splines"]["columns"]
    paths = []
    for spline in (rows[0], rows[-1], columns[0], columns[-1]):
        points = spline["points_native"]
        paths.append({"start": point(points[0]), "closed": False,
                      "segments": [{"kind": "cubic", "c1": point(points[index + 1]),
                                    "c2": point(points[index + 2]), "end": point(points[index + 3])}
                                   for index in range(0, len(points) - 1, 3)]})
    return paths


def native_boundary_bounds(doc, mesh):
    factor = PageGeometry.read(doc, doc.ActivePage).factor
    curve = native_curve(doc, PageGeometry(0, 0, factor), boundary_paths(mesh))
    box = curve.BoundingBox
    return [round(float(getattr(box, key)) * factor * 10000)
            for key in ("Left", "Top", "Right", "Bottom")]
