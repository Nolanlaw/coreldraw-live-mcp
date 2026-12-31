# Modified for the CorelDRAW 2019 local fork; see CHANGELOG.md.
"""Read complete native curves without opening, copying or editing a document."""
import hashlib
import json

from core.ops.index import _rounded, _safe_attr


def _curve_readback_reference(shape, geo, curve=None):
    curve = shape.Curve if curve is None else curve
    result = []
    for sub in curve.SubPaths:
        native_nodes = list(sub.Nodes)
        nodes = [tuple(_rounded(v) for v in geo.public_point(n.PositionX, n.PositionY)) for n in native_nodes]
        node_info = [{"index": int(n.Index), "type": int(n.Type)} for n in native_nodes]
        segments = []
        for seg in sub.Segments:
            item = {"type": int(seg.Type)}
            for stem in ("StartingControlPoint", "EndingControlPoint"):
                x, y = _safe_attr(seg, stem + "X"), _safe_attr(seg, stem + "Y")
                if x is not None and y is not None:
                    item[stem] = tuple(_rounded(v) for v in geo.public_point(x, y))
            segments.append(item)
        result.append({"closed": bool(sub.Closed), "nodes": nodes, "node_info": node_info, "segments": segments})
    return result


def _curve_elements_readback(elements, geo):
    """Decode the ordered array without sampling nodes or control points."""
    result = []
    current = None
    controls = []
    last_flags = 0

    def finish():
        if current is None:
            return
        if controls:
            raise ValueError("Incomplete native cubic controls")
        if current["closed"]:
            # GetCurveInfo repeats the starting node for the closing segment.
            nodes = current["nodes"]
            if not last_flags & 8 or len(nodes) < 2 or nodes[-1] != nodes[0]:
                raise ValueError("Incomplete native closed path")
            nodes.pop()
            current["node_info"].pop()
        result.append(current)

    for x, y, kind, node_type, flags in elements:
        point = tuple(_rounded(v) for v in geo.public_point(x, y))
        if kind == 0:
            finish()
            current = {"closed": bool(flags & 8), "nodes": [point],
                       "node_info": [{"index": 1, "type": node_type}], "segments": []}
        elif kind == 3:
            if current is None or len(controls) >= 2:
                raise ValueError("Invalid native cubic controls")
            controls.append(point)
        elif kind in (1, 2):
            if current is None or len(controls) != (2 if kind == 2 else 0):
                raise ValueError("Invalid native segment sequence")
            item = {"type": kind - 1}
            if controls:
                item.update(StartingControlPoint=controls[0], EndingControlPoint=controls[1])
                controls = []
            current["segments"].append(item)
            current["nodes"].append(point)
            current["node_info"].append({"index": len(current["nodes"]), "type": node_type})
        else:
            raise ValueError("Unknown native curve element type")
        last_flags = flags
    finish()
    return result


def _aliased(elements):
    # pywin32 311 can alias every SAFEARRAY(RECORD) entry to the first.
    return len(elements) > 1 and all(row == elements[0] for row in elements[1:])


def _curve_from_bulk(curve, geo, getter):
    elements = [(float(e.PositionX), float(e.PositionY), int(e.ElementType), int(e.NodeType), int(e.Flags))
                for e in getter()]
    if _aliased(elements):
        raise ValueError("Aliased native curve records")
    result = _curve_elements_readback(elements, geo)
    paths = curve.SubPaths
    if (len(result) != int(paths.Count)
            or sum(len(p["nodes"]) for p in result) != int(curve.Nodes.Count)
            or sum(len(p["segments"]) for p in result) != int(curve.Segments.Count)):
        raise ValueError("Native curve counts differ from the array")
    for i, item in enumerate(result, 1):
        sub = paths.Item(i)
        if (item["closed"] != bool(sub.Closed) or len(item["nodes"]) != int(sub.Nodes.Count)
                or len(item["segments"]) != int(sub.Segments.Count)):
            raise ValueError("Native subpath counts or closure differ")
    return result


def _read_detail(shape, geo, curve, reference, fallback=None):
    curve = shape.Curve if curve is None else curve
    if hasattr(shape, "_oleobj_") and bool(shape.Layer.Master):
        return reference(shape, geo, curve)
    getter = _safe_attr(curve, "GetCurveInfo")
    if getter is not None:
        try:
            return _curve_from_bulk(curve, geo, getter)
        except Exception:
            # A bad array or adapter must fall back to all nodes and segments.
            pass
    try:
        return reference(shape, geo, curve)
    except Exception:
        recover = fallback(shape) if fallback is not None else None
        if recover is None:
            raise
        return recover(shape, detail=True)


def _read_signature(shape, geo, curve, reference, fallback=None):
    curve = shape.Curve if curve is None else curve
    if hasattr(shape, "_oleobj_") and bool(shape.Layer.Master):
        # v21 may reuse another page's cached master DisplayCurve array.
        return reference(shape, geo, curve)
    getter = _safe_attr(curve, "GetCurveInfo")
    if getter is None:
        return _read_detail(shape, geo, curve, reference, fallback)
    elements = []
    try:
        for item in getter():
            x, y = geo.public_point(item.PositionX, item.PositionY)
            elements.append([_rounded(x) + 0.0, _rounded(y) + 0.0,
                             int(item.ElementType), int(item.NodeType), int(item.Flags)])
    except Exception:
        recover = fallback(shape) if fallback is not None else None
        if recover is None:
            raise
        return recover(shape, detail=False)
    if _aliased(elements):
        return _read_detail(shape, geo, curve, reference, fallback)
    encoded = json.dumps(elements, separators=(",", ":")).encode("ascii")
    return {"format": "corel_curve_elements_mm_v1", "elements": len(elements),
            "sha256": hashlib.sha256(encoded).hexdigest()}


def _curve_readback(shape, geo, curve=None):
    """Read complete native geometry, including the reference fallback."""
    return _read_detail(shape, geo, curve, _curve_readback_reference)


def _curve_signature(shape, geo, curve=None):
    """Retain all controls, node types and closure flags at 1e-5 mm precision."""
    return _read_signature(shape, geo, curve, _curve_readback_reference)
