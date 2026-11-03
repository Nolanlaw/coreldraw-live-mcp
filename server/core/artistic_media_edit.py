"""Existing native calligraphic strokes: parameter/path edits and exact scope."""
from typing import Literal
from pydantic import Field, model_validator
from core.contract_base import Target, Subpath
from core.mesh_fills import RGB
from core.artistic_media import (_activate, _parameters, _restore, DEFAULT_FIELDS,
                                 read_artistic_resources, verify_calligraphic)
from core.coordinates import PageGeometry
from core.geometry import native_curve

ARTISTIC_EDIT = "artistic_media.set_calligraphic"


class SetCalligraphicStroke(Target):
    op: Literal["artistic_media.set_calligraphic"] = ARTISTIC_EDIT
    width_mm: float | None = Field(default=None, ge=0.762, le=254)
    angle_degrees: float | None = Field(default=None, ge=0, le=360)
    rgb: RGB | None = None
    scale_with_object: bool | None = None
    paths: list[Subpath] | None = Field(default=None, min_length=1, max_length=1)

    @model_validator(mode="after")
    def has_change(self):
        if all(getattr(self, key) is None for key in ("width_mm", "angle_degrees", "rgb", "scale_with_object", "paths")):
            raise ValueError("Change at least one calligraphic parameter or control path")
        return self


def calligraphic_pair(shape):
    kind = int(shape.Type)
    if kind == 18:
        groups = [shape]
    elif kind == 3:
        groups = [s for s in shape.GetLinkedShapes(8) if int(s.Type) == 18]
    else:
        raise ValueError("Inspect an existing native calligraphic group or control curve")
    if len(groups) != 1:
        raise ValueError("Expected one linked native artistic-media group")
    group = groups[0]
    controls = list(group.GetLinkedShapes(6))
    if len(controls) != 1 or int(controls[0].Type) != 3:
        raise ValueError("Expected one linked native artistic-media control curve")
    if kind == 3 and str(controls[0].StaticID) != str(shape.StaticID):
        raise ValueError("Selected curve is not the native artistic-media control")
    return group, controls[0]


def preflight_calligraphic(shape, doc, read_curve):
    group, control = calligraphic_pair(shape)
    if any(bool(s.Locked) or not bool(s.Layer.Editable) or int(s.Effects.Count) for s in (group, control)):
        raise ValueError("Resolve locked layers, objects or other effects before editing this stroke")
    if int(control.Curve.SubPaths.Count) != 1 or int(group.Fill.Type) != 1:
        raise ValueError("Calligraphic edits currently require one control path and a uniform native fill")
    states = read_artistic_resources(doc, [group], read_curve)
    if states[str(group.StaticID)]["parameters"]["mode"] != "calligraphic":
        raise ValueError("Use the corresponding mode contract for this native artistic-media stroke")
    return group, control


def edit_calligraphic(doc, shape, op):
    group, control = calligraphic_pair(shape)
    app = doc.Application
    tool, selection, optimization = str(app.ActiveToolStateGuid), app.ActiveSelectionRange, bool(app.Optimization)
    source = defaults = None
    gid, cid = str(group.StaticID), str(control.StaticID)
    group_name, control_name = str(group.Name), str(control.Name)
    old_children = list(group.Shapes)
    child_names = [str(child.Name) for child in old_children]
    old_children = None
    original_fill = group.Fill.GetCopy() if "rgb" not in op else None
    try:
        app.Optimization = False
        doc.ClearSelection()
        source = _activate(app)
        defaults = {key: source.GetProperty(key) for key in DEFAULT_FIELDS}
        control.CreateSelection()
        source = _activate(app)
        if _parameters(source)["mode"] != "calligraphic":
            raise RuntimeError("ARTISTIC_MEDIA_READBACK_FAILED: selected mode changed after preflight")
        if "paths" in op:
            control.Curve.CopyAssign(native_curve(doc, PageGeometry.read(doc, doc.ActivePage), op["paths"]))
            app.Refresh()
        for key, name, factor in (("width_mm", "MaxStrokeWidth", 10000),
                                  ("angle_degrees", "NibAngle", 1000000),
                                  ("scale_with_object", "ScaleWithObject", 1)):
            if key in op:
                value = op[key] if key == "scale_with_object" else round(op[key] * factor)
                if key == "angle_degrees":
                    value %= 360000000
                source.SetProperty(name, value)
                source.GetProperty(name)
                app.Refresh()
        groups = [s for s in control.GetLinkedShapes(8) if int(s.Type) == 18]
        if len(groups) != 1 or str(groups[0].StaticID) != gid or str(control.StaticID) != cid:
            raise RuntimeError("ARTISTIC_MEDIA_READBACK_FAILED: group/control identity changed")
        group = groups[0]
        # Corel regenerates the filled curve and clears its group name. These
        # user-facing identities are restored inside the same native group.
        group.Name, control.Name = group_name, control_name
        children = list(group.Shapes)
        if len(children) == len(child_names) == 1:
            children[0].Name = child_names[0]
        if "rgb" in op:
            group.Fill.ApplyUniformFill(app.CreateRGBColor(*op["rgb"]))
        else:
            group.Fill.CopyAssign(original_fill)
        return group, {"group_id": gid, "control_id": cid, "native_artistic_parameters": _parameters(source)}
    finally:
        _restore(app, doc, source, defaults, selection, tool, optimization)


def _input_paths(curve):
    if not isinstance(curve, list) or len(curve) != 1 or not curve[0].get("nodes"):
        raise RuntimeError("ARTISTIC_MEDIA_READBACK_FAILED: missing independent control geometry")
    path = curve[0]
    segments = []
    for index, segment in enumerate(path["segments"]):
        value = {"kind": "line" if segment["type"] == 0 else "cubic",
                 "end": path["nodes"][(index+1) % len(path["nodes"])]}
        if segment["type"] != 0:
            value.update(c1=segment["StartingControlPoint"], c2=segment["EndingControlPoint"])
        segments.append(value)
    return [{"start": path["nodes"][0], "segments": segments, "closed": path["closed"]}]


def artistic_fill_permissions(previous, current, operations, receipts):
    """A native group fill propagates to its existing generated ink only."""
    permissions = {}
    edits = {receipt.get("shape_id"): op for op, receipt in zip(operations, receipts)
             if op["op"] in {"fill.set_rgb", "fill.set_cmyk"}}
    for gid, op in edits.items():
        if previous.get(gid, {}).get("native_type") != 18:
            continue
        children = {key for key, shape in previous.items() if gid in shape.get("parent_path", [])}
        if children != {key for key, shape in current.items() if gid in shape.get("parent_path", [])}:
            raise RuntimeError("ARTISTIC_MEDIA_READBACK_FAILED: uniform fill regenerated unexpected objects")
        fields, color_type = (("RGBRed", "RGBGreen", "RGBBlue"), 5) if op["op"] == "fill.set_rgb" else (
            ("CMYKCyan", "CMYKMagenta", "CMYKYellow", "CMYKBlack"), 2)
        for key in (gid, *children):
            fill = current.get(key, {}).get("fill", {})
            color = fill.get("color", {})
            if fill.get("type") != 1 or color.get("Type") != color_type or [color.get(k) for k in fields] != op["value"]:
                raise RuntimeError("ARTISTIC_MEDIA_READBACK_FAILED: generated ink uniform color differs")
            permissions.setdefault(key, set()).add("fill")
    return permissions


def artistic_edit_permissions(previous, current, operations, receipts):
    permissions, created, deleted = {}, set(), set()
    for op, receipt in zip(operations, receipts):
        if op["op"] != ARTISTIC_EDIT:
            continue
        gid, cid = receipt["group_id"], receipt["control_id"]
        if any(key not in previous or key not in current for key in (gid, cid)):
            raise RuntimeError("ARTISTIC_MEDIA_READBACK_FAILED: missing persistent group/control identity")
        group, control = previous[gid], previous[cid]
        for key in (gid, cid):
            if previous[key].get("name") != current[key].get("name"):
                raise RuntimeError("ARTISTIC_MEDIA_READBACK_FAILED: a stroke name changed")
        old_children = {key for key, shape in previous.items() if gid in shape.get("parent_path", [])}
        new_children = {key for key, shape in current.items() if gid in shape.get("parent_path", [])}
        new_ids, old_ids = new_children-old_children, old_children-new_children
        if set(receipt["created_ids"]) != new_ids or set(receipt["deleted_ids"]) != old_ids:
            raise RuntimeError("ARTISTIC_MEDIA_READBACK_FAILED: regenerated child scope differs")
        original = group.get("artistic_media", {}).get("parameters", {})
        old_curve = control.get("artistic_media", {}).get("control_curve", control.get("curve"))
        expected = {key: op.get(key, original.get(key)) for key in ("width_mm", "angle_degrees", "scale_with_object")}
        expected.update(paths=op.get("paths", _input_paths(old_curve)), rgb=op.get("rgb", [0, 0, 0]),
                        name="", layer=group.get("layer", ""))
        proof = {**receipt, "created_ids": [gid, cid, *new_children]}
        verify_calligraphic(current, expected, proof, expected_fill=group["fill"] if "rgb" not in op else None)
        if control.get("fill") != current[cid].get("fill"):
            raise RuntimeError("ARTISTIC_MEDIA_READBACK_FAILED: control paint changed")
        permissions.setdefault(gid, set()).update({"bounds", "artistic_media"})
        permissions.setdefault(cid, set()).add("artistic_media")
        if "rgb" in op:
            permissions[gid].add("fill")
        if "paths" in op:
            permissions[cid].update({"bounds", "curve", "node_count"})
            old_fill = control.get("native_styles", {}).get("fill")
            new_fill = current[cid].get("native_styles", {}).get("fill")
            if old_fill != new_fill:
                # Actual CopyAssign gold: an absent disabled paint becomes its
                # three native zero defaults. Other paint leaves stay guarded.
                zeros = {"type": "0", "overprint": "0", "winding": "0"}
                if old_fill not in (None, {}) or not isinstance(new_fill, dict) or not new_fill or any(
                        key not in zeros or value != zeros[key] for key, value in new_fill.items()):
                    raise RuntimeError("ARTISTIC_MEDIA_READBACK_FAILED: unrequested control fill state changed")
                permissions[cid].add("fill")
        for key in old_children & new_children:
            permissions.setdefault(key, set()).update({"bounds", "curve", "node_count"})
            if "rgb" in op:
                permissions[key].add("fill")
        created.update(new_ids)
        deleted.update(old_ids)
    return permissions, created, deleted
