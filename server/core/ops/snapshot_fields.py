# Modified for the CorelDRAW 2019 local fork; see CHANGELOG.md.
"""Native shape fields and document resources used by both snapshot readers."""
from contextlib import contextmanager

from core.advanced_fills import (
    bind_transparency_resource, generated_transparency_name, read_fill_details, read_transparency_resources,
)
from core.appearance import read_native_styles, read_text_runs
from core.artistic_media import read_artistic_resources
from core.bitmaps import inspect_bitmap
from core.clones import read_clone_state
from core.constants import cdr, shape_type
from core.coordinates import PageGeometry
from core.dimensions import read_dimension, verify_dimension_number
from core.effects import read_effects
from core.geometry import ellipse_parameters
from core.mesh_placement import read_mesh_placement
from core.mesh_readback import read_mesh_resources
from core.ops import curves, index
from core.ops.index import _rounded, _safe_attr
from core.text_flow import read_text_flow_state


def _shape_type_name(shape):
    return shape_type(int(_safe_attr(shape, "Type", -1)))


@contextmanager
def _with_bottom_left_reference(doc):
    old = _safe_attr(doc, "ReferencePoint")
    try:
        doc.ReferencePoint = cdr("cdrBottomLeft")
        yield
    finally:
        if old is not None:
            doc.ReferencePoint = old


def _dimension_geometry(shape, geo, detail):
    # v21 dimensions may have a null DisplayCurve. Shape.Curve is invalid here.
    curve = shape.DisplayCurve

    def reader(value, local):
        if value is None:
            return None
        frame = PageGeometry(0, 0, geo.factor) if local else geo
        return curves._curve_signature(shape, frame, value)

    dimension = read_dimension(shape, geo, reader)
    dimension["display_curve_available"] = curve is not None
    doc = shape.Page.Parent.Parent
    verify_dimension_number(dimension, str(shape.Dimension.TextShape.Text.Story.Text),
                            lambda value, unit: float(doc.Application.ConvertUnits(value, 3, unit)))
    read = curves._curve_readback if detail else curves._curve_signature
    return {"display_curve": read(shape, geo, curve) if curve is not None else None, "dimension": dimension}


def _primitive_geometry(shape, geo, detail, native_kind=None):
    kind = int(shape.Type) if native_kind is None else int(native_kind)
    if kind not in (1, 2, 4, 14):
        return {}
    if kind == 14:
        return _dimension_geometry(shape, geo, detail)
    try:
        curve = shape.DisplayCurve
    except AttributeError:
        if hasattr(shape, "_oleobj_"):
            raise
        return {}
    read = curves._curve_readback if detail else curves._curve_signature
    result = {"display_curve": read(shape, geo, curve)}
    if kind == 4:
        result["native_shape"] = {name: int(getattr(shape.Polygon, name)) for name in ("Sides", "Type", "Sharpness")}
    elif kind == 2:
        try:
            result["native_shape"] = ellipse_parameters(shape, geo)
        except AttributeError:
            if hasattr(shape, "_oleobj_"):
                raise
    return result


_COLOR_FIELDS = ("Type", "Name", "RGBRed", "RGBGreen", "RGBBlue", "CMYKCyan", "CMYKMagenta", "CMYKYellow", "CMYKBlack")


def _color_query(path):
    fields = []
    for name in _COLOR_FIELDS:
        value = "." + name
        if name.startswith("RGB"):
            value = f"iif(.Type=5,{value},null)"
        elif name.startswith("CMYK"):
            value = f"iif(.Type=2,{value},null)"
        fields.append(value)
    return path + "[array(" + ",".join(fields) + ")]"


_TEXT_PAINT_QUERY = '@com.Text.Story.Characters.Item(1,1)[array(' + ','.join([
    '.Start', '.Length', '.Fill.Type', _color_query('.Fill.UniformColor'),
    '.Outline.Type', '.Outline.Width', _color_query('.Outline.Color')]) + ')]'


def _row_color(row):
    return {k: v for k, v in zip(_COLOR_FIELDS, row) if isinstance(v, (str, int, float))} or None


def _text_color(value):
    result = index._color(value)
    if result:
        kind = result.get("Type")
        result = {k: v for k, v in result.items() if not k.startswith(("RGB", "CMYK"))
                  or (kind == 5 and k.startswith("RGB")) or (kind == 2 and k.startswith("CMYK"))}
    return result


def _query_text_paint(evaluate, offset, geo):
    # v21 CQL reverses Count/Start. Check that it read the requested range.
    query = _TEXT_PAINT_QUERY.replace("Characters.Item(1,1)", f"Characters.Item(1,{offset + 1})")
    try:
        values = evaluate(query)
    except Exception:
        return None
    if not isinstance(values, (tuple, list)) or len(values) != 7 or tuple(values[:2]) != (offset, 1):
        return None
    fill_type, fill_color, outline_type, width, outline_color = values[2:]
    return {"fill": {"type": fill_type, "color": _row_color(fill_color)},
            "outline": {"type": outline_type, "width_mm": _rounded((width or 0) * geo.factor),
                        "color": _row_color(outline_color) if outline_type else None}}


def _text_paint(shape, geo, story_text):
    """Read first-character paint, since v21 can change aggregate frame colors on reflow."""
    if not story_text:
        return None
    from core.appearance import text_paint_span

    span = text_paint_span(shape)
    if span is None:
        return None
    if str(getattr(span, "Text", story_text[:1])).startswith(("\r", "\n")) and hasattr(shape, "_oleobj_"):
        from core.appearance import read_control_range_paints

        basic = read_control_range_paints(shape, [span])[0]["basic"]
        outline = basic["outline"]
        outline["width_mm"] = _rounded(outline.pop("width_native") * geo.factor)
        if outline["type"] == 0:
            outline.update(width_mm=0, color=None)
        return basic
    evaluate = _safe_attr(shape, "Evaluate")
    if evaluate is not None:
        paint = _query_text_paint(evaluate, int(getattr(span, "Start", 0)), geo)
        if paint is not None:
            return paint
    fill, outline = span.Fill, span.Outline
    return {"fill": {"type": fill.Type, "color": _text_color(_safe_attr(fill, "UniformColor"))},
            "outline": {"type": outline.Type, "width_mm": _rounded((outline.Width or 0) * geo.factor),
                        "color": _text_color(_safe_attr(outline, "Color")) if outline.Type else None}}


def _bitmap_state(shape, geo):
    try:
        shape.Bitmap.Image
    except AttributeError:
        if hasattr(shape, "_oleobj_"):
            raise
        return {}
    value = inspect_bitmap(shape)
    for key in ("shape_id", "name", "geo"):
        value.pop(key, None)
    value.update(crop_curve=curves._curve_signature(shape, geo, shape.Bitmap.CropEnvelope),
                 source_frame=curves._curve_signature(shape, geo, shape.Bitmap.BoundingBoxPath))
    return {"bitmap": value}


def _text_flow(shape, native_kind):
    if int(native_kind) != 6:
        return {}
    try:
        text_type = int(shape.Text.Type)
        if text_type not in {1, 3}:
            return {"text_native_type": text_type}
        state = read_text_flow_state(shape)
    except AttributeError:
        if hasattr(shape, "_oleobj_"):
            raise
        return {}  # Earlier non-COM fixtures lack the frame interface.
    state.pop("story_text")
    state.pop("text_runs")
    from core.text_flow import read_frame_properties

    properties = read_frame_properties(shape)
    if properties is not None:
        state["frame_properties"] = properties
    return {"text_native_type": text_type, "text_flow": state}


def _clone_state(shape):
    state = read_clone_state(shape)
    if not state["is_clone"] and not state["clone_ids"]:
        return {}
    links = None
    if state["is_clone"]:
        links = {native: state[key] for key, native in (
            ("fill_linked", "FillLinked"), ("outline_linked", "OutlineLinked"), ("shape_linked", "ShapeLinked"),
            ("transform_linked", "TransformLinked"), ("bitmap_color_mask_linked", "BitmapColorMaskLinked"))}
    return {"clone": {"parent_id": state["clone_parent_id"], "child_ids": state["clone_ids"], "links": links}}


def _symbol_state(shape):
    if int(shape.Type) != 23:
        return {}
    return {"symbol": {"definition_name": str(shape.Symbol.Definition.Name)}}


def _add_fill(item, shape, geo, kind, pattern_resources):
    if int(kind) in {1, 2, 3, 4, 5, 6}:
        details = read_fill_details(shape, geo, pattern_resources)
        if details is not None:
            item["fill_details"] = details


def _add_styles(item, shape, paint_cache, native_kind=None):
    clone = _clone_state(shape)
    item.update(clone)
    item.update(_symbol_state(shape))
    options = {} if native_kind is None else {"native_kind": native_kind}
    if clone.get("clone", {}).get("parent_id") is not None:
        options["native_clone"] = True
    styles = read_native_styles(shape, paint_cache, **options)
    if styles is not None:
        item["native_styles"] = styles


def _add_details(item, shape, geo, detail, table_metadata, *, native_kind=None, effect_count=None):
    def signature(curve):
        return curves._curve_signature(shape, geo, curve)

    if native_kind is None:
        effects = read_effects(shape, geo, index._color, read_curve=signature)
        if effects is not None:
            item["effects"] = effects
    elif effect_count:
        item["effects"] = read_effects(shape, geo, index._color, int(effect_count), signature)
    item.update(_primitive_geometry(shape, geo, detail, native_kind))
    runs = read_text_runs(shape) if native_kind is None else read_text_runs(shape, native_kind=native_kind)
    if runs is not None:
        from core.appearance import update_text_font_summary
        from core.paragraph_markers import marker_shape_metadata

        item["text_runs"] = runs
        update_text_font_summary(item, runs)
        item.update(marker_shape_metadata(runs))
    item.update(_text_flow(shape, int(shape.Type) if native_kind is None else native_kind))
    sid = str(shape.StaticID) if native_kind is None else item["shape_id"]
    table = table_metadata.get(sid) if table_metadata is not None else None
    if table is not None:
        item["table"] = table


def _add_style_links(item, shape, style_names):
    from core.named_style_readback import read_shape_style_links, read_style_set_paints

    links = read_shape_style_links(shape, allowed_names=style_names)
    item["style_links"] = [] if links is None else links
    if not item.get("clone"):
        paints = read_style_set_paints(shape, item["style_links"])
        if paints is not None:
            item.setdefault("native_styles", {}).update(paints)


def _add_masks(items, walker):
    masks = {item["shape_id"]: item for item in items
             if generated_transparency_name(item.get("native_styles")) is not None}
    shadow_groups = {item["shape_id"] for item in items if item["native_type"] == 16}
    live_masks = {item["shape_id"]: item for item in items if item["native_type"] == 1
                  and item["parent_path"] and item["parent_path"][-1] in shadow_groups
                  and item["shape_id"] not in masks}
    if not masks and not live_masks:
        return
    native = {str(shape.StaticID): shape for shape, _, _ in walker}
    resources = read_transparency_resources(native[sid] for sid in masks)
    resources.update(read_transparency_resources((native[sid] for sid in live_masks), implicit_generated=True))
    for sid, item in masks.items():
        item["native_styles"] = bind_transparency_resource(item["native_styles"], resources[sid])
    for sid, item in {**masks, **live_masks}.items():
        item["embedded_mask_resource"] = resources[sid]


def _add_meshes(items, walker, geo):
    meshes = {item["shape_id"]: item for item in items if item["native_type"] == 20}
    if not meshes:
        return
    native = {str(shape.StaticID): shape for shape, _, _ in walker}
    resources = read_mesh_resources(native[sid] for sid in meshes)
    for sid, item in meshes.items():
        item["mesh"] = resources[sid]
        item["mesh_placement"] = read_mesh_placement(native[sid], resources[sid], geo)


def _add_artistic_media(items, walker, doc, geo, scoped, groups):
    artistic = {item["shape_id"]: item for item in items if item["native_type"] == 18}
    if scoped and groups and any(item["native_type"] == 3 for item in items):
        inspected = {item["shape_id"] for item in items}
        for sid, group in groups.items():
            if sid not in artistic and any(str(control.StaticID) in inspected for control in group.GetLinkedShapes(6)):
                artistic[sid] = None
    if not artistic:
        return
    native = {str(shape.StaticID): shape for shape, _, _ in walker}
    resources = read_artistic_resources(doc, (native[sid] for sid in artistic),
                                        lambda shape: curves._curve_readback(shape, geo))
    for item in items:
        if item["shape_id"] in resources:
            item["artistic_media"] = resources[item["shape_id"]]
