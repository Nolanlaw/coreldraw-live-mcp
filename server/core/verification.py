"""Deterministic semantic differences; process-local IDs are explicit."""
from copy import deepcopy


def differences(before, after, path="", limit=20):
    result = []
    if type(before) is not type(after):
        return [{"path": path, "before": before, "after": after}]
    if isinstance(before, dict):
        for key in sorted(before.keys() | after.keys()):
            if key not in before or key not in after:
                result.append({"path": f"{path}/{key}", "before": before.get(key), "after": after.get(key)})
            else:
                result.extend(differences(before[key], after[key], f"{path}/{key}", limit))
            if len(result) >= limit:
                break
    elif isinstance(before, (list, tuple)):
        if len(before) != len(after):
            return [{"path": path + "/length", "before": len(before), "after": len(after)}]
        for index, (left, right) in enumerate(zip(before, after)):
            result.extend(differences(left, right, f"{path}/{index}", limit))
            if len(result) >= limit:
                break
    elif before != after:
        result.append({"path": path, "before": before, "after": after})
    return result[:limit]


def reopened_content(state):
    """Compare page/object structure while explicitly rebinding StaticIDs.

    Shape order, names (including duplicate names), type, hierarchy, text,
    geometry, styles and layers remain part of the comparison.
    """
    state = deepcopy(state)
    factor = state["pages"][0]["canvas"]["native_units_to_mm"] if state["pages"] else 1
    state["origin"] = [round(float(value) * factor, 5) for value in state["origin"]]
    # Document.Unit is the COM caller's numeric unit. Corel opens a new COM
    # document with its default unit, independently of the saved ruler units.
    # Compare physical content in millimetres and retain the actual ruler units.
    state["unit"] = "canonical_mm"
    for page in state["pages"]:
        for key in ("native_page_left", "native_page_top", "native_units_to_mm"):
            page["canvas"].pop(key, None)
        ids = {shape["shape_id"]: f"object:{index}" for index, shape in enumerate(page["shapes"])}
        for shape in page["shapes"]:
            shape["shape_id"] = ids[shape["shape_id"]]
            shape["parent_path"] = [ids.get(key, key) for key in shape["parent_path"]]
            if "connection" in shape:
                for key in ("source_id", "target_id"):
                    shape["connection"][key] = ids.get(shape["connection"][key], shape["connection"][key])
    return state


def check_patch(before, after, operations, results, allowed_changes=None):
    """Verify changed fields and preservation of every non-target object."""
    previous = {shape["shape_id"]: shape for shape in before["shapes"]}
    current = {shape["shape_id"]: shape for shape in after["shapes"]}
    permissions = {}
    expected_new = set()
    expected_deleted = set()
    field_map = {
        "text.set_content": {"text", "bounds", "text_overflow"},
        "text.set_style": {"text_style", "bounds", "text_overflow"},
        "shape.move": {"bounds", "curve"}, "shape.resize": {"bounds", "curve"},
        "shape.set_bounds": {"bounds", "curve"},
        "shape.rotate": {"bounds", "curve", "rotation_degrees"},
        "curve.set_paths": {"bounds", "curve", "node_count"},
        "fill.set_rgb": {"fill"}, "fill.set_cmyk": {"fill"}, "fill.remove": {"fill"},
        "outline.set": {"outline"},
        "connector.set_ports": {"bounds", "connection"},
        "shape.move_to_layer": {"layer"},
    }
    for op, receipt in zip(operations, results):
        kind, sid = op["op"], receipt.get("shape_id")
        if sid and sid not in previous:
            expected_new.add(sid)
        if kind == "bitmap.trace":
            expected_new.update(receipt.get("created_ids", []))
        if kind == "shape.delete":
            expected_deleted.add(sid)
            expected_deleted.update(key for key, shape in previous.items() if sid in shape["parent_path"])
        if sid:
            permissions.setdefault(sid, set()).update(field_map.get(kind, set()))
        if kind == "shape.group":
            for target in op["shape_ids"]:
                key = target if target in previous else next((k for k, s in previous.items() if s["name"] == target), target)
                permissions.setdefault(key, set()).update({"parent_path", "layer"})
    if allowed_changes is not None:
        explicit = {}
        for item in allowed_changes:
            key = str(item["object_id"])
            fields = set(item["properties"])
            if "text_bounds" in fields:
                fields.remove("text_bounds")
                fields.add("bounds")
            explicit[key] = fields
        for key in permissions:
            permissions[key].intersection_update(explicit.get(key, set()))
    # Moving a group changes the layer of its nested children as a consequence,
    # while keeping their hierarchy and all other fields protected.
    moved_layers = {}
    for op, receipt in zip(operations, results):
        sid = receipt.get("shape_id")
        if op["op"] == "shape.move_to_layer" and sid:
            moved_layers[sid] = op["layer"]
    for sid, layer in list(moved_layers.items()):
        if "layer" in permissions.get(sid, set()):
            for key, item in previous.items():
                if sid in item.get("parent_path", []):
                    permissions.setdefault(key, set()).add("layer")
                    moved_layers.setdefault(key, layer)
    for sid, layer in moved_layers.items():
        if sid in current and current[sid].get("layer") != layer:
            raise RuntimeError(f"READBACK_FAILED: destination layer differs for {sid}")
    if moved_layers and all(op["op"] in {"shape.move_to_layer", "layer.create"} for op in operations):
        before_order = [item["shape_id"] for item in before["shapes"] if item["shape_id"] not in moved_layers]
        after_order = [item["shape_id"] for item in after["shapes"] if item["shape_id"] not in moved_layers]
        if before_order != after_order:
            raise RuntimeError("PRESERVATION_FAILED: relative order of unmoved objects changed")
    # Parent bounding boxes and native attached connector endpoints are
    # mechanically derived from the edited target, rather than unrelated edits.
    for key in list(permissions):
        for ancestor in previous.get(key, {}).get("parent_path", []):
            if ancestor in previous:
                permissions.setdefault(ancestor, set()).add("bounds")
    for key, shape in previous.items():
        relation = shape.get("connection", {})
        if any(target in permissions for target in (relation.get("source_id"), relation.get("target_id")) if target):
            permissions.setdefault(key, set()).update({"bounds", "connection"})
            if relation and current.get(key, {}).get("connection"):
                for field in ("source_id", "target_id"):
                    if relation[field] != current[key]["connection"][field]:
                        raise RuntimeError("PRESERVATION_FAILED: connector relationship changed")
    for field in ("canvas", "native_unit", "reference_point"):
        if before[field] != after[field]:
            raise RuntimeError(f"PRESERVATION_FAILED: document/page setting changed: {field}")
    added_layers = {op["name"] for op in operations if op["op"] == "layer.create"}
    if [layer for layer in after["layers"] if layer["name"] not in added_layers] != before["layers"]:
        raise RuntimeError("PRESERVATION_FAILED: an existing layer changed")
    if current.keys() - previous.keys() != expected_new:
        raise RuntimeError("PRESERVATION_FAILED: unexpected object creation")
    if previous.keys() - current.keys() != expected_deleted:
        raise RuntimeError("PRESERVATION_FAILED: unexpected object deletion")
    changes = []
    for key in previous.keys() & current.keys():
        changed = {field for field in previous[key].keys() | current[key].keys()
                   if previous[key].get(field) != current[key].get(field)}
        disallowed = changed - permissions.get(key, set())
        if disallowed:
            detail = {field: {"before": previous[key].get(field), "after": current[key].get(field)} for field in sorted(disallowed)}
            raise RuntimeError(f"PRESERVATION_FAILED: object {key} changed protected fields {detail}")
        if changed:
            changes.append({"shape_id": key, "properties": sorted(changed)})
    # A font-family request is not permission to reset bold/italic/size or move
    # the text. Check final intent in addition to the broad field allowlist.
    text_intent={}
    for op,receipt in zip(operations,results):
        sid=receipt.get('shape_id')
        if sid not in previous or op['op'] not in {'text.set_style','text.set_content'}:
            continue
        desired=text_intent.setdefault(sid,dict(previous[sid].get('text_style',{})))
        if op['op']=='text.set_style':
            for argument,field in [('font_family','Font'),('font_size_pt','Size'),('bold','Bold')]:
                if argument in op:desired[field]=op[argument]
    for sid,desired in text_intent.items():
        shape=current[sid];actual=shape['text_style']
        for field in ('Size','Bold','Italic'):
            if desired.get(field) is not None and abs(float(actual[field])-float(desired[field]))>0.001:
                raise RuntimeError(f'READBACK_FAILED: unrequested text style change: {sid}/{field}')
        if actual.get('Font')!=desired.get('Font'):
            from core.fonts import glyph_coverage
            resolved=glyph_coverage(str(desired['Font']),shape.get('text','')).get('resolved_font')
            if str(actual.get('Font','')).casefold() not in {str(desired.get('Font','')).casefold(),str(resolved or '').casefold()}:
                raise RuntimeError(f'READBACK_FAILED: requested text font differs for {sid}')
        geometry_requested=any(receipt.get('shape_id')==sid and op['op'] in
            {'shape.move','shape.resize','shape.rotate','shape.set_bounds'} for op,receipt in zip(operations,results))
        if not geometry_requested and any(abs(shape['bounds'][key]-previous[sid]['bounds'][key])>0.001 for key in ('x','y')):
            raise RuntimeError(f'READBACK_FAILED: unrequested text movement for {sid}')
    for op, receipt in zip(operations, results):
        shape = current.get(receipt.get("shape_id"))
        kind = op["op"]
        if shape is None:
            continue
        if kind == "text.set_content" and shape.get("text") != op["value"]:
            raise RuntimeError("READBACK_FAILED: text change did not take effect")
        if kind in {"text.create_frame", "text.create_artistic"}:
            if shape.get("text") != op["text"]:
                raise RuntimeError("READBACK_FAILED: created text differs")
            if shape["bounds"]["width"] > op["bounds"]["width"] + 0.01 or shape["bounds"]["height"] > op["bounds"]["height"] + 0.01:
                raise RuntimeError("TEXT_DOES_NOT_FIT: actual Corel text bounds exceed the requested available area")
            if shape.get("text_overflow"):
                raise RuntimeError("TEXT_OVERFLOW: Corel reports a paragraph overflow")
        desired = {}
        if kind in {"shape.create_rectangle", "shape.create_ellipse", "shape.set_bounds", "bitmap.import"}:
            desired = op["bounds"]
        elif kind == "shape.move":
            desired = {key: op[key] for key in ("x", "y")}
        elif kind == "shape.resize":
            desired = {key: op[key] for key in ("width", "height")}
        if any(abs(shape["bounds"][key] - value) > 0.001 for key, value in desired.items()):
            raise RuntimeError(f"READBACK_FAILED: requested geometry differs for {receipt['shape_id']}")
    return {"protected_objects_unchanged": True, "changed": changes,
            "created": sorted(expected_new), "deleted": sorted(expected_deleted)}
