"""Corel constants loaded from the connected host's own type library.

The documented 2019 values allow pure Python test doubles. A real connection
must successfully load its library; unknown values are never guessed.
"""
REFERENCE = {
    "cdrMillimeter": 3, "cdrBottomLeft": 5, "cdrTextShape": 6,
    "cdrRectangleShape": 1, "cdrEllipseShape": 2, "cdrCurveShape": 3,
    "cdrPolygonShape": 4, "cdrBitmapShape": 5, "cdrGroupShape": 7,
    "cdrContourGroupShape":13,
    "cdrBlendGroupShape":10,"cdrExtrudeGroupShape":11,"cdrBevelGroupShape":15,
    "cdrDropShadowGroupShape":16,"cdrArtisticMediaGroupShape":18,"cdrMeshFillShape":20,
    "cdrLinearDimensionShape":14,
    "cdrConnectorShape": 19, "cdrRGBColorImage": 4, "cdrPNG": 802,
    "cdrSVG": 1345, "cdrCurrentPage": 1, "cdrNoFill": 0, "cdrUniformFill": 1,
    "cdrBMP": 769, "cdrJPEG": 774, "cdrTIFF": 772, "cdrColorMixed": 99, "cdrCustom": 0,
    "cdrTraceLineArt": 1, "cdrTraceLogo": 2, "cdrTraceDetailedLogo": 3, "cdrTraceClipart": 4,
    "cdrTraceLowQualityImage": 5, "cdrTraceHighQualityImage": 6,
    "cdrTraceTechnical": 7, "cdrTraceLineDrawing": 8,
}
VALUES = dict(REFERENCE)
SOURCE = {"source": "documented_2019_reference", "verified_host": False}


def load_from_application(app):
    import pythoncom
    library, _ = app._oleobj_.GetTypeInfo().GetContainingTypeLib()
    values = {}
    for index in range(library.GetTypeInfoCount()):
        if library.GetTypeInfoType(index) == pythoncom.TKIND_ENUM:
            info = library.GetTypeInfo(index)
            for item in range(info.GetTypeAttr().cVars):
                desc = info.GetVarDesc(item)
                values[info.GetNames(desc.memid)[0]] = desc.value
    missing = set(REFERENCE) - values.keys()
    if missing:
        raise RuntimeError(f"Host type library lacks required constants: {sorted(missing)}")
    VALUES.clear()
    VALUES.update(values)
    attr = library.GetLibAttr()
    SOURCE.update(source="installed_type_library", verified_host=True,
                  guid=str(attr[0]), major=attr[3], minor=attr[4])


def cdr(name):
    return VALUES[name]


def shape_type(value):
    for key, label in (
        ("cdrRectangleShape", "rectangle"), ("cdrEllipseShape", "ellipse"),
        ("cdrCurveShape", "curve"), ("cdrPolygonShape", "polygon"),
        ("cdrBitmapShape", "bitmap"), ("cdrTextShape", "text"),
        ("cdrGroupShape", "group"), ("cdrConnectorShape", "connector"),
        ("cdrContourGroupShape","contour_group"),
        ("cdrBlendGroupShape","blend_group"),("cdrExtrudeGroupShape","extrude_group"),
        ("cdrBevelGroupShape","bevel_group"),("cdrDropShadowGroupShape","shadow_group"),
        ("cdrArtisticMediaGroupShape","artistic_media_group"),("cdrMeshFillShape","mesh_fill"),
        ("cdrLinearDimensionShape","dimension"),
    ):
        if value == cdr(key):
            return label
    return "unknown"
