"""Native v21 calligraphic strokes and persistent control/group readback."""
from copy import deepcopy
from typing import Literal
from pydantic import Field
from core.contract_base import Model, Subpath
from core.mesh_fills import RGB
from core.coordinates import PageGeometry
from core.geometry import native_curve

ARTISTIC_CREATE = "artistic_media.create_calligraphic"
ART_TOOL = "5f85ccba-041c-11d4-b32e-00a0c9e8a837"
CALLIGRAPHIC = "6a38bf24-8983-42ce-9885-8d47a3fb2234"
DEFAULT_FIELDS = ("ActiveTool", "MaxStrokeWidth", "NibAngle", "ScaleWithObject")


class CreateCalligraphicStroke(Model):
    op: Literal["artistic_media.create_calligraphic"] = ARTISTIC_CREATE
    paths: list[Subpath] = Field(min_length=1, max_length=1)
    width_mm: float = Field(ge=0.762, le=254)
    angle_degrees: float = Field(default=45, ge=0, le=360)
    rgb: RGB
    scale_with_object: bool = True
    name: str = ""
    layer: str = ""


def _activate(app):
    app.ActiveToolStateGuid = ART_TOOL
    app.Refresh()
    if int(app.ActiveTool) != 103 or str(app.ActiveToolStateGuid).strip("{}").lower() != ART_TOOL:
        raise RuntimeError("ARTISTIC_MEDIA_ACTIVATION_FAILED: native tool is not active")
    return app.FrameWork.Application.DataContext.GetDataSource("ArtisticMediaDS")


def _parameters(source):
    if not bool(source.GetProperty("IsBarEnabled")):
        raise RuntimeError("ARTISTIC_MEDIA_READBACK_FAILED: native stroke property bar is disabled")
    mode = str(source.GetProperty("ActiveTool")).strip("{}").lower()
    return {"mode": "calligraphic" if mode == CALLIGRAPHIC else "unmodeled",
            "mode_guid": mode, "width_mm": float(source.GetProperty("MaxStrokeWidth")) / 10000,
            "angle_degrees": float(source.GetProperty("NibAngle")) / 1000000,
            "scale_with_object": bool(source.GetProperty("ScaleWithObject"))}


def _restore(app, doc, source, defaults, selection, tool, optimization):
    if source is not None and defaults is not None:
        doc.ClearSelection()
        for key, value in defaults.items():
            source.SetProperty(key, value)
            source.GetProperty(key)
    selection.CreateSelection()
    app.ActiveToolStateGuid = tool
    app.Optimization = optimization


def read_artistic_resources(doc, groups, read_curve):
    """Read actual saved stroke parameters, with selection/tool/defaults restored."""
    groups = list(groups)
    if not groups:
        return {}
    if not hasattr(groups[0], "_oleobj_"):
        # Pure unit-test shape fixtures have no native CUI host. Real COM
        # objects continue through the strict relationship/parameter reader.
        return {}
    app = doc.Application
    old_tool, selection = str(app.ActiveToolStateGuid), app.ActiveSelectionRange
    old_document, old_page = app.ActiveDocument, app.ActiveDocument.ActivePage
    target_page, target_selection = doc.ActivePage, None
    optimization = bool(app.Optimization)
    identity = (str(doc.FilePath), str(doc.Name), bool(doc.Dirty))
    defaults = source = None
    result = {}
    try:
        app.Optimization = False
        doc.Activate()
        target_selection = app.ActiveSelectionRange
        doc.ClearSelection()
        source = _activate(app)
        defaults = {key: source.GetProperty(key) for key in DEFAULT_FIELDS}
        for group in groups:
            controls = list(group.GetLinkedShapes(6))  # installed cdrLinkDirectControls
            if len(controls) != 1 or int(controls[0].Type) != 3:
                raise RuntimeError("ARTISTIC_MEDIA_READBACK_FAILED: expected one native control curve")
            control = controls[0]
            group.Page.Activate()
            control.CreateSelection()  # this switches to Pick, so activate after it
            source = _activate(app)
            info = doc.SelectionInfo
            gid, cid = str(group.StaticID), str(control.StaticID)
            if str(info.NaturalMediaGroup.StaticID) != gid or str(info.NaturalMediaControlShape.StaticID) != cid:
                raise RuntimeError("ARTISTIC_MEDIA_READBACK_FAILED: native selection relationship differs")
            value = {"format": "native_artistic_media_v1", "group_id": gid, "control_id": cid,
                     "parameters": _parameters(source)}
            result[gid] = {**deepcopy(value), "role": "group",
                           "generated_curves": {str(child.StaticID): read_curve(child)
                                                for child in group.Shapes if int(child.Type) == 3}}
            result[cid] = {**deepcopy(value), "role": "control", "control_curve": read_curve(control)}
        return result
    finally:
        doc.Activate()
        target_page.Activate()
        _restore(app, doc, source, defaults, target_selection if target_selection is not None else selection, old_tool, False)
        old_document.Activate()
        old_page.Activate()
        selection.CreateSelection()
        app.ActiveToolStateGuid = old_tool
        app.Optimization = optimization
        if identity != (str(doc.FilePath), str(doc.Name), bool(doc.Dirty)):
            raise RuntimeError("ARTISTIC_MEDIA_PRESERVATION_FAILED: parameter inspection changed document state")


def create_calligraphic(doc, layer, op):
    """Create a new editable control curve and dynamic native media group."""
    app = doc.Application
    old_tool, selection = str(app.ActiveToolStateGuid), app.ActiveSelectionRange
    optimization = bool(app.Optimization)
    source = defaults = None
    try:
        app.Optimization = False
        doc.ClearSelection()
        source = _activate(app)
        defaults = {key: source.GetProperty(key) for key in DEFAULT_FIELDS}
        spine = layer.CreateCurve(native_curve(doc, PageGeometry.read(doc, doc.ActivePage), op["paths"]))
        spine.Name = op["name"] + " control" if op["name"] else ""
        spine.Fill.ApplyNoFill()
        spine.Outline.SetNoOutline()
        spine.CreateSelection()
        source = _activate(app)
        source.SetProperty("ActiveTool", CALLIGRAPHIC)
        source.GetProperty("ActiveTool")
        desired = round(op["width_mm"] * 10000)
        current = float(source.GetProperty("MaxStrokeWidth"))
        # An unchanged setter does not materialize a new native stroke.
        for width in (40000.0 if desired != 40000 else 80000.0, desired):
            if current != width:
                source.SetProperty("MaxStrokeWidth", width)
                current = float(source.GetProperty("MaxStrokeWidth"))
                app.Refresh()
                if current != width:
                    raise RuntimeError("ARTISTIC_MEDIA_READBACK_FAILED: native width control differs")
        source.SetProperty("NibAngle", round(op["angle_degrees"] * 1000000) % 360000000)
        source.GetProperty("NibAngle")
        source.SetProperty("ScaleWithObject", op["scale_with_object"])
        source.GetProperty("ScaleWithObject")
        app.Refresh()
        groups = [s for s in spine.GetLinkedShapes(8) if int(s.Type) == 18]
        if len(groups) != 1:
            raise RuntimeError("ARTISTIC_MEDIA_READBACK_FAILED: native dynamic group was not created")
        group = groups[0]
        group.Name = op["name"] or f"agent_{group.StaticID}"
        if not op["name"]:
            spine.Name = group.Name + " control"
        group.Fill.ApplyUniformFill(app.CreateRGBColor(*op["rgb"]))
        group.Outline.SetNoOutline()
        return group, {"group_id": str(group.StaticID), "control_id": str(spine.StaticID),
                       "native_artistic_parameters": _parameters(source)}
    finally:
        _restore(app, doc, source, defaults, selection, old_tool, optimization)


def _verify_control(curve, paths):
    if len(curve) != 1:
        raise RuntimeError("ARTISTIC_MEDIA_READBACK_FAILED: control path count differs")
    actual, wanted = curve[0], paths[0]
    points = [wanted["start"], *(segment["end"] for segment in wanted["segments"])]
    segments = list(wanted["segments"])
    if wanted["closed"]:
        if points[-1] == points[0]:
            points.pop()
        else:
            segments.append({"kind": "line", "end": wanted["start"]})
    def same(a, b):
        return len(a) == len(b) and all(abs(x-y) <= 0.00011 for x, y in zip(a, b))
    if (actual["closed"] != wanted["closed"] or len(actual["nodes"]) != len(points)
            or len(actual["segments"]) != len(segments)
            or any(not same(a, b) for a, b in zip(actual["nodes"], points))):
        raise RuntimeError("ARTISTIC_MEDIA_READBACK_FAILED: control geometry differs")
    for actual_segment, segment in zip(actual["segments"], segments):
        if actual_segment["type"] != (0 if segment["kind"] == "line" else 1):
            raise RuntimeError("ARTISTIC_MEDIA_READBACK_FAILED: control segment type differs")
        if segment["kind"] == "cubic" and any(not same(actual_segment[key], segment[control])
                for key, control in (("StartingControlPoint", "c1"), ("EndingControlPoint", "c2"))):
            raise RuntimeError("ARTISTIC_MEDIA_READBACK_FAILED: control handles differ")


def _verify_stroke_parameters(group, control, gid, cid, op):
    parameters = None
    for shape, role in ((group, "group"), (control, "control")):
        state = shape.get("artistic_media", {})
        if (state.get("group_id") != gid or state.get("control_id") != cid or state.get("role") != role):
            raise RuntimeError("ARTISTIC_MEDIA_READBACK_FAILED: persistent stroke relationship differs")
        if parameters is not None and state.get("parameters") != parameters:
            raise RuntimeError("ARTISTIC_MEDIA_READBACK_FAILED: group/control parameters disagree")
        parameters = state.get("parameters", {})
    delta_angle = (parameters.get("angle_degrees", -999) - op["angle_degrees"]) % 360
    if (parameters.get("mode") != "calligraphic" or parameters.get("mode_guid") != CALLIGRAPHIC
            or abs(parameters.get("width_mm", -1) - op["width_mm"]) > 0.000051
            or min(delta_angle, 360-delta_angle) > 0.0000011
            or parameters.get("scale_with_object") is not op["scale_with_object"]):
        raise RuntimeError("ARTISTIC_MEDIA_READBACK_FAILED: requested stroke parameters differ")


def _verify_stroke_ink(current, group, gid, cid, receipt, op, expected_fill):
    descendants = {key: value for key, value in current.items() if gid in value.get("parent_path", [])}
    if not descendants or set(receipt["created_ids"]) != {gid, cid, *descendants}:
        raise RuntimeError("ARTISTIC_MEDIA_READBACK_FAILED: generated vector scope differs")
    for shape in (group, *descendants.values()):
        curves = shape.get("curve")
        if isinstance(curves, dict):
            curves = group.get("artistic_media", {}).get("generated_curves", {}).get(shape["shape_id"])
        if shape is not group and (shape.get("native_type") != 3 or shape["parent_path"] != [gid]
                or not curves or any(not path["closed"] for path in curves)):
            raise RuntimeError("ARTISTIC_MEDIA_READBACK_FAILED: generated stroke is not editable closed vector ink")
        color = shape.get("fill", {}).get("color", {})
        paint_ok = (shape.get("fill") == expected_fill if expected_fill is not None else
                    shape.get("fill", {}).get("type") == 1 and color.get("Type") == 5
                    and [color.get(key) for key in ("RGBRed", "RGBGreen", "RGBBlue")] == list(op["rgb"]))
        if not paint_ok or shape.get("outline", {}).get("type") != 0:
            raise RuntimeError("ARTISTIC_MEDIA_READBACK_FAILED: generated stroke color or outline differs")


def verify_calligraphic(current, op, receipt, *, expected_fill=None):
    """Check actual relationships, parameters, path geometry and generated ink."""
    gid, cid = receipt["group_id"], receipt["control_id"]
    group, control = current.get(gid, {}), current.get(cid, {})
    if group.get("native_type") != 18 or control.get("native_type") != 3:
        raise RuntimeError("ARTISTIC_MEDIA_READBACK_FAILED: native group or control type differs")
    if group.get("parent_path") or control.get("parent_path") or group.get("layer") != control.get("layer"):
        raise RuntimeError("ARTISTIC_MEDIA_READBACK_FAILED: stroke is not on the requested top-level layer")
    if (op.get("layer") and group.get("layer") != op["layer"]) or (op.get("name") and
            (group.get("name") != op["name"] or control.get("name") != op["name"] + " control")):
        raise RuntimeError("ARTISTIC_MEDIA_READBACK_FAILED: requested name or layer differs")
    _verify_stroke_parameters(group, control, gid, cid, op)
    control_curve = control.get("artistic_media", {}).get("control_curve", control.get("curve", []))
    _verify_control(control_curve, op["paths"])
    if control.get("fill", {}).get("type") != 0 or control.get("outline", {}).get("type") != 0:
        raise RuntimeError("ARTISTIC_MEDIA_READBACK_FAILED: control curve has unexpected ink")
    _verify_stroke_ink(current, group, gid, cid, receipt, op, expected_fill)
