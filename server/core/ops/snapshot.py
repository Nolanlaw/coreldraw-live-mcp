# Modified for the CorelDRAW 2019 local fork; see CHANGELOG.md.
"""Inspect a page or a supplied shape collection without changing document state."""
from core.advanced_fills import read_pattern_resources
from core.color_context import read_color_context
from core.constants import cdr, shape_type
from core.coordinates import PageGeometry
from core.layout_readback import layer_record, native_page_layout
from core.ops import curves, snapshot_fields as fields
from core.ops.index import _color, _rounded, _safe_attr, _walk_shapes
from core.style_values import read_text_overflow
from core.tables import read_table_graph
from core.text_edits import _get_text_content


# CQL executes these read-only, constant property queries inside Corel instead
# of making dozens of RPC calls per object. Unsupported channel getters return
# null, just as the legacy reader does. No model-supplied expression is run.
_SHAPE_QUERY = 'array(' + ','.join([
    '@com.StaticID','@com.Name','@com.Type','@com.Layer.Name',
    '@com.LeftX','@com.BottomY','@com.SizeWidth','@com.SizeHeight',
    '@com.Locked','@com.RotationAngle','@com.Fill.Type',
    fields._color_query('@com.Fill.UniformColor'), '@com.Outline.Type','@com.Outline.Width',
    fields._color_query('@com.Outline.Color'), 'iif(@com.Type=6,@com.Text.Contents,null)',
    'iif(@com.Type=6,@com.Text.Story.Text,null)',
    'iif(@com.Type=6,array(@com.Text.Story.Font,@com.Text.Story.Size,'
    '@com.Text.Story.Bold,@com.Text.Story.Italic),null)',
    'iif(@com.Type=6,iif(@com.Text.Type=1 or @com.Text.Type=3,@com.Text.Overflow,false),false)',
    'iif(@com.Type=3,@com.Curve.Nodes.Count,null)',
    '@com.Effects.Count']) + ')'
_SHAPE_QUERY = '@com[' + _SHAPE_QUERY.replace('@com.', '.') + ']'
_TRAVERSAL_QUERY = _SHAPE_QUERY[:-2] + ",.PowerClip.Shapes.Count,.Shapes.Count)]"
_DIRECT_READ = object()


def _traversal_row(shape):
    evaluate = _safe_attr(shape, "Evaluate")
    values = None
    children = None
    if evaluate is not None:
        try:
            values = evaluate(_TRAVERSAL_QUERY)
        except Exception:
            children = _safe_attr(shape, "Shapes")
            if children is None or not int(children.Count):
                raise
            # v21 contour groups have no uniform group color. Read their
            # properties directly and continue through the generated children.
            values = _DIRECT_READ
        else:
            if not isinstance(values, (tuple, list)) or len(values) != 23:
                raise RuntimeError("Native CQL traversal returned an unexpected structure")
            sid = str(values[0])
            int(values[2])  # Validate the native type before descending.
            return sid, values[:21], int(values[21] or 0), int(values[22] or 0)
    sid = str(shape.StaticID)
    int(shape.Type)
    contents = _safe_attr(_safe_attr(shape, "PowerClip"), "Shapes")
    clipped = int(contents.Count) if contents is not None else 0
    child_count = int(children.Count) if children is not None else None
    return sid, values, clipped, child_count


def _walk_snapshot_shapes(shapes, parent_path=None):
    for shape in shapes:
        sid, values, clipped, child_count = _traversal_row(shape)
        yield shape, parent_path or [], values
        if child_count is None:
            children = _safe_attr(shape, "Shapes")
            child_count = int(children.Count) if children is not None else 0
        if child_count:
            yield from _walk_snapshot_shapes(shape.Shapes, [*(parent_path or []), sid])
        if clipped:
            yield from _walk_snapshot_shapes(shape.PowerClip.Shapes, [*(parent_path or []), sid, "powerclip"])


def _apply_text_paint(item, shape, geo, story_text):
    paint = fields._text_paint(shape, geo, story_text)
    if paint is not None:
        item.update(paint)
    if item["outline"]["type"] == 0:
        item["outline"].update(width_mm=0, color=None)


def _batched_shape(shape, parent, page_index, geo, curve_detail, values=None,
                   paint_cache=None, pattern_resources=None, table_metadata=None):
    if values is _DIRECT_READ:
        return None
    evaluate = _safe_attr(shape, "Evaluate")
    if evaluate is None:
        return None
    row = evaluate(_SHAPE_QUERY) if values is None else values
    if not isinstance(row, (tuple, list)) or len(row) != 21:
        raise RuntimeError("Native CQL snapshot returned an unexpected structure")
    (sid, name, kind, layer, left, bottom, width, height, locked, angle, fill_type, fill_color,
     outline_type, outline_width, outline_color, contents, story, style, overflow, node_count, effect_count) = row
    # Connectors need endpoint identities. Nonstandard colors need the full reader.
    if int(kind) == cdr("cdrConnectorShape"):
        return None
    if fill_color[0] not in {0, 2, 5} or outline_color[0] not in {0, 2, 5}:
        return None
    item = {
        "shape_id": str(sid), "name": str(name or ""), "type": shape_type(int(kind)), "native_type": int(kind),
        "page": page_index, "layer": str(layer or ""), "parent_path": parent,
        "bounds": {"x": _rounded((left - geo.left) * geo.factor),
                   "y": _rounded((geo.top - bottom - height) * geo.factor),
                   "width": _rounded(width * geo.factor), "height": _rounded(height * geo.factor)},
        "locked": bool(locked), "rotation_degrees": _rounded(angle or 0),
        "fill": {"type": fill_type, "color": fields._row_color(fill_color)},
        "outline": {"type": outline_type, "width_mm": _rounded((outline_width or 0) * geo.factor),
                    "color": fields._row_color(outline_color)},
    }
    if item["type"] == "text":
        known = isinstance(overflow, (bool, int)) and overflow in (0, 1, -1)
        item.update(text=str(contents if contents is not None else story or ""), editable_text=True,
                    text_style=dict(zip(("Font", "Size", "Bold", "Italic"), style)),
                    text_overflow=bool(overflow) if known else None)
        _apply_text_paint(item, shape, geo, story)
    if item["type"] == "curve":
        item["curve"] = curves._curve_readback(shape, geo) if curve_detail else curves._curve_signature(shape, geo)
        item["node_count"] = int(node_count)
    if int(kind) == 5:
        item.update(fields._bitmap_state(shape, geo))
    fields._add_fill(item, shape, geo, kind, pattern_resources)
    fields._add_styles(item, shape, paint_cache, kind)
    fields._add_details(item, shape, geo, curve_detail, table_metadata, native_kind=kind, effect_count=effect_count)
    return item


def _direct_text(item, shape, geo):
    item["text"] = _get_text_content(shape.Text)
    item["editable_text"] = True
    story = shape.Text.Story
    item["text_style"] = {name: _safe_attr(story, name) for name in ("Font", "Size", "Bold", "Italic")}
    item["text_overflow"] = read_text_overflow(shape)
    # Non-COM fixtures can omit the character interface.
    _apply_text_paint(item, shape, geo, str(story.Text) if hasattr(story, "Characters") else None)


def _direct_shape(shape, parent, page, geo, *, omit_layer, curve_detail, read_curve_detail,
                  paint_cache, pattern_resources, table_metadata):
    bounds = geo.read_bounds(shape)
    item = {
        "shape_id": str(shape.StaticID), "name": str(_safe_attr(shape, "Name", "") or ""),
        "type": fields._shape_type_name(shape), "native_type": int(shape.Type),
        "page": int(page.Index),
        "layer": None if omit_layer else str(_safe_attr(_safe_attr(shape, "Layer"), "Name", "") or ""),
        "parent_path": parent, "bounds": {key: _rounded(value) for key, value in vars(bounds).items()},
        "locked": bool(_safe_attr(shape, "Locked", False)),
        "rotation_degrees": _rounded(_safe_attr(shape, "RotationAngle", 0) or 0),
    }
    fill = _safe_attr(shape, "Fill")
    item["fill"] = {"type": _safe_attr(fill, "Type"), "color": _color(_safe_attr(fill, "UniformColor"))}
    outline = _safe_attr(shape, "Outline")
    item["outline"] = {"type": _safe_attr(outline, "Type"),
                       "width_mm": _rounded((_safe_attr(outline, "Width", 0) or 0) * geo.factor),
                       "color": _color(_safe_attr(outline, "Color"))}
    if item["type"] == "text":
        _direct_text(item, shape, geo)
    if item["type"] == "curve":
        curve = _safe_attr(shape, "Curve")
        if curve is not None:
            read = curves._curve_readback if read_curve_detail else curves._curve_signature
            item["curve"] = read(shape, geo)
            item["node_count"] = int(curve.Nodes.Count)
    if int(shape.Type) == 5:
        item.update(fields._bitmap_state(shape, geo))
    if item["type"] == "connector":
        start, end = shape.Connector.StartPoint, shape.Connector.EndPoint
        item["connection"] = {
            "source_id": str(start.Shape.StaticID), "target_id": str(end.Shape.StaticID),
            "start": [_rounded(v) for v in geo.public_point(start.PositionX, start.PositionY)],
            "end": [_rounded(v) for v in geo.public_point(end.PositionX, end.PositionY)],
        }
    fields._add_styles(item, shape, paint_cache)
    fields._add_fill(item, shape, geo, shape.Type, pattern_resources)
    fields._add_details(item, shape, geo, curve_detail, table_metadata)
    return item


def _dimension_roots(walker):
    roots = set()
    for shape, _, values in walker:
        cached = values is not None and values is not _DIRECT_READ
        kind = int(values[2]) if cached else int(shape.Type)
        if kind == 14:
            roots.add(str(values[0]) if cached else str(shape.StaticID))
    return roots


def _page_resources(walker):
    embedded_patterns = []
    artistic_groups = {}
    for shape, _, values in walker:
        if values is not None and values is not _DIRECT_READ:
            kind, fill_type = int(values[2]), int(values[10])
        else:
            kind = int(shape.Type)
            fill_type = int(_safe_attr(_safe_attr(shape, "Fill"), "Type", 0) or 0)
        if kind == 18:
            artistic_groups[str(shape.StaticID)] = shape
        if kind in {1, 2, 3, 4, 5, 6} and fill_type == 9 and int(shape.Fill.Pattern.Type) in {1, 2}:
            embedded_patterns.append(shape)
    return read_pattern_resources(embedded_patterns), artistic_groups


def _matches_scope(shape, geo, shape_ids, text_query, region_mm):
    if shape_ids is not None and str(shape.StaticID) not in shape_ids:
        return False
    if text_query is not None:
        if (int(shape.Type) != cdr("cdrTextShape")
                or text_query.casefold() not in _get_text_content(shape.Text).casefold()):
            return False
    if region_mm is not None:
        box = geo.read_bounds(shape)
        if (box.x + box.width < region_mm["x"] or box.y + box.height < region_mm["y"]
                or box.x > region_mm["x"] + region_mm["width"] or box.y > region_mm["y"] + region_mm["height"]):
            return False
    return True


def _document_state(doc, page, geo, items, truncated):
    layers = []
    for layer in _safe_attr(page, "Layers", []) or []:
        layers.append({"name": str(layer.Name), "visible": bool(layer.Visible),
                       "editable": bool(layer.Editable), "printable": bool(layer.Printable)})
    if hasattr(doc, "_oleobj_"):
        layers = [layer_record(layer) for layer in page.Layers]
    state = {
        "name": str(_safe_attr(doc, "FileName", "") or _safe_attr(doc, "Name", "Untitled")),
        "path": str(_safe_attr(doc, "FilePath", "") or ""),
        "modified": bool(_safe_attr(doc, "Dirty", _safe_attr(doc, "Modified", False))),
        "native_unit": int(_safe_attr(doc, "Unit", 3)), "reference_point": _safe_attr(doc, "ReferencePoint"),
        "pages": int(doc.Pages.Count), "current_page": int(page.Index),
        "canvas": {"width": _rounded(page.SizeWidth * geo.factor), "height": _rounded(page.SizeHeight * geo.factor),
                   "unit": "mm", "coordinate_space": "page_top_left", "x_axis": "right", "y_axis": "down",
                   "bounds_include_outline": False, "native_page_left": geo.left, "native_page_top": geo.top,
                   "native_units_to_mm": geo.factor},
        "layers": layers, "shape_count_returned": len(items), "truncated": truncated, "shapes": items,
    }
    context = read_color_context(doc)
    if context is not None:
        state["color_context"] = context
    state.update(native_page_layout(doc, page))
    return state


def inspect_document_raw(doc, page_index=0, include_shapes=True, max_shapes=1000,
                         *, curve_detail=True, shape_ids=None, text_query=None, use_native_batch=True,
                         region_mm=None, _geometry=None, _shapes=None, _style_names=None):
    page = doc.MasterPage if page_index == -1 else (doc.ActivePage if page_index == 0 else doc.Pages(page_index))
    geo = PageGeometry.read(doc, page) if _geometry is None else _geometry
    native_page_index = int(page.Index)
    items = []
    truncated = False
    if not include_shapes:
        return _document_state(doc, page, geo, items, truncated)

    # Symbol editing layers expose their shapes but have no native Layer.Name.
    # Use the direct reader for supplied collections and omit the layer name.
    if _shapes is not None:
        use_native_batch = False
    collection = page.Shapes if _shapes is None else _shapes
    if use_native_batch:
        walker = list(_walk_snapshot_shapes(collection))
    else:
        walker = [(shape, parent, None) for shape, parent in _walk_shapes(collection)]
    tables = read_table_graph(walker, geo)
    dimension_roots = _dimension_roots(walker)
    patterns, artistic_groups = _page_resources(walker)
    paint_cache = {}
    for shape, parent, values in walker:
        # Undo regenerates dimension lines on v21's 0.0001 mm grid. Keep their
        # full controls even when ordinary curves use compact signatures.
        detail = curve_detail or bool(dimension_roots.intersection(parent))
        if not _matches_scope(shape, geo, shape_ids, text_query, region_mm):
            continue
        if len(items) == max_shapes:
            truncated = True
            break
        item = None
        if use_native_batch:
            item = _batched_shape(shape, parent, native_page_index, geo, detail, values, paint_cache, patterns, tables)
            if item is not None and hasattr(shape, "_oleobj_") and bool(shape.Layer.Master):
                from core.master_geometry import resolve_master_geometry

                resolve_master_geometry(item)
        if item is None:
            item = _direct_shape(shape, parent, page, geo, omit_layer=_shapes is not None,
                                 curve_detail=curve_detail, read_curve_detail=detail, paint_cache=paint_cache,
                                 pattern_resources=patterns, table_metadata=tables)
        if _style_names is not None:
            fields._add_style_links(item, shape, _style_names)
        items.append(item)

    scoped = shape_ids is not None or text_query is not None or region_mm is not None
    fields._add_masks(items, walker)
    fields._add_meshes(items, walker, geo)
    fields._add_artistic_media(items, walker, doc, geo, scoped, artistic_groups)
    return _document_state(doc, page, geo, items, truncated)
