"""Native Mesh node preparation and same-document, undoable replacement.

Only owned isolated CDRs are rewritten. Corel authors every requested color
record; native ImportEx receives its resources before TreeNode.GetCopy and
Shape.ReplaceWith preserve the original object identity in one command group.
"""
from copy import deepcopy
from dataclasses import dataclass
import gc
from pathlib import Path
import tempfile
from zipfile import ZipFile

from core.cdr_mesh import read_mesh_sections, decode_mesh_section
from core.cdr_mesh_edit import encode_mesh_section, rewrite_single_mesh_cdr
from core.mesh_fills import apply_mesh, preflight_mesh
from core.mesh_nodes import edit_mesh_nodes, guard_mesh_color_model
from core.mesh_readback import read_mesh_resources
from core.mesh_boundary import native_boundary_bounds
from core.coordinates import PageGeometry

MESH_NODE_OP = "fill.set_mesh_nodes"


def _cleanup_mesh_staging(temporary):
    # A closed COM document can remain in pywin32 reference cycles. Error
    # paths without a color factory used to skip collection and mask the real
    # validation error with WinError32 during TemporaryDirectory cleanup.
    gc.collect()
    try:
        temporary.cleanup()
        return {"released": True}
    except OSError as exc:
        return {"released": False, "deferred_directory": temporary.name, "error": str(exc)}


@dataclass
class MeshNodePlan:
    temporary: object
    edited_cdr: Path
    shape_id: str
    source_mesh: dict
    expected_mesh: dict
    bounds: tuple
    expected_bounds: tuple
    color_warnings: tuple[str, ...] = ()

    def cleanup(self):
        """Called by the owning COM completion callback, including after timeout."""
        return _cleanup_mesh_staging(self.temporary)


def _bounds(shape):
    return tuple(float(getattr(shape, name)) for name in ("LeftX", "BottomY", "SizeWidth", "SizeHeight"))


def _color_rgb(app, color):
    if color["kind"] != "cmyk":
        return list(color["rgb"])
    native = app.CreateCMYKColor(*(value * 100 / 255 for value in color["cmyk_u8"]))
    native.ConvertToRGB()
    return [int(native.RGBRed), int(native.RGBGreen), int(native.RGBBlue)]


def _native_color_record(app, template, rgb, transparency, active, page):
    """Use a native scratch Mesh with the source document's color context."""
    scratch = None
    try:
        scratch = app.OpenDocument(str(template), 0)
        for existing in list(scratch.ActivePage.Shapes):
            existing.Delete()
        scratch.Unit = 3
        sample = scratch.ActiveLayer.CreateRectangle2(0, 0, 10, 10)
        sample.Name = "native-mesh-color-factory"
        sample.CreateSelection()
        sample, _ = apply_mesh(sample, {"op": "fill.create_mesh", "rows": 1, "columns": 1,
                                       "base_rgb": list(rgb)}, scratch)
        if transparency:
            sample, _ = apply_mesh(sample, {"op": "fill.set_mesh_transparency",
                                            "transparency": transparency}, scratch)
        mesh = read_mesh_resources([sample])[str(sample.StaticID)]
        colors = [node["color"] for node in mesh["nodes"]]
        if any(color != colors[0] for color in colors):
            raise RuntimeError("MESH_COLOR_FAILED: native factory nodes differ")
        color = colors[0]
        if color.get("rgb") != list(rgb) or abs(color["transparency"] - transparency) > 0.5 / 255 + 1e-9:
            raise RuntimeError("MESH_COLOR_FAILED: native factory RGB or alpha differs")
        return deepcopy(color)
    finally:
        sample = None
        gc.collect()
        if scratch is not None:
            scratch.Dirty = False
            scratch.Close()
        active.Activate()
        page.Activate()
        gc.collect()


def prepare_mesh_node_plan(shape, op, doc):
    """Prepare resources before the original document's command group starts."""
    preflight_mesh(shape, op)
    root = Path(__file__).resolve().parents[2] / "output/.pattern-readback"
    root.mkdir(parents=True, exist_ok=True)
    temporary = tempfile.TemporaryDirectory(prefix="mesh-edit-", dir=root)
    directory = Path(temporary.name)
    app, page = doc.Application, doc.ActivePage
    identity = (str(doc.FilePath), str(doc.Name), bool(doc.Dirty))
    old_tool = str(app.ActiveToolStateGuid)
    old_selection = app.ActiveSelectionRange
    scratch = None
    try:
        original_bounds = _bounds(shape)
        source = directory / "native-source.cdr"
        scratch = shape.CreateDocumentFrom(True)
        scratch.SaveAs(str(source), app.CreateStructSaveAsOptions())
        scratch.Dirty = False
        scratch.Close()
        scratch = None
        gc.collect()
        doc.Activate()
        page.Activate()
        with ZipFile(source) as archive:
            meshes = read_mesh_sections(archive)
        if len(meshes) != 1:
            raise ValueError("Mesh node editing needs one isolated native Mesh")
        mesh = meshes[0]
        colors, source_rgb, cache = {}, {}, {}
        color_warnings = []
        policy = {key: op[key] for key in ("preserve_color_model", "color_model_policy") if key in op}
        for edit in op["nodes"]:
            row, column = edit["row"], edit["column"]
            grid = mesh["grid"]
            if row >= grid["node_rows"] or column >= grid["node_columns"]:
                raise ValueError("Mesh node is outside the inspected grid")
            node = mesh["nodes"][row * grid["node_columns"] + column]
            if "rgb" not in edit and "transparency" not in edit:
                continue
            warning = guard_mesh_color_model(node["color"], edit, **policy)
            if warning:
                color_warnings.append(warning)
            preserved_rgb = _color_rgb(app, node["color"])
            source_rgb[(row, column)] = preserved_rgb
            rgb = edit.get("rgb", preserved_rgb)
            alpha = edit.get("transparency", node["color"]["transparency"])
            key = (tuple(rgb), float(alpha))
            if key not in cache:
                cache[key] = _native_color_record(app, source, rgb, alpha, doc, page)
            colors[(row, column)] = cache[key]
        model = edit_mesh_nodes(mesh, op["nodes"], colors, source_rgb, **policy,
                                validate_orientation=op.get("validate_orientation", True))
        payload = encode_mesh_section(model)
        expected = decode_mesh_section(payload)
        edited = directory / "native-edited.cdr"
        geometry_bounds = None
        if any("x_local_mm" in edit for edit in op["nodes"]):
            geometry_bounds = {"before": native_boundary_bounds(doc, mesh),
                               "after": native_boundary_bounds(doc, expected)}
        rewrite = rewrite_single_mesh_cdr(source, edited, payload, geometry_bounds=geometry_bounds)
        expected_bounds = original_bounds
        update = rewrite["geometry_bounds_update"]
        if update is not None:
            before_box, after_box = update["before"], update["after"]
            unit = PageGeometry.read(doc, page).factor * 10000
            expected_bounds = (original_bounds[0] + (after_box[0] - before_box[0]) / unit,
                               original_bounds[1] + (after_box[3] - before_box[3]) / unit,
                               (after_box[2] - after_box[0]) / unit,
                               (after_box[1] - after_box[3]) / unit)
        if identity != (str(doc.FilePath), str(doc.Name), bool(doc.Dirty)):
            raise RuntimeError("MESH_PRESERVATION_FAILED: preparation changed source identity or Dirty state")
        return MeshNodePlan(temporary, edited, str(shape.StaticID), mesh, expected, original_bounds, expected_bounds,
                            tuple(color_warnings))
    except Exception as exc:
        if scratch is not None:
            scratch.Dirty = False
            scratch.Close()
            scratch = None
        exc.mesh_staging_cleanup = _cleanup_mesh_staging(temporary)
        raise
    finally:
        doc.Activate()
        page.Activate()
        app.ActiveToolStateGuid = old_tool
        old_selection.CreateSelection()


def apply_mesh_node_plan(shape, plan, doc):
    """Called inside the original transaction; all staging is already prepared."""
    if plan is None or str(shape.StaticID) != plan.shape_id:
        raise ValueError("Mesh node writes require the matching prepared native plan")
    actual = read_mesh_resources([shape])[plan.shape_id]
    actual.pop("coordinate_space")
    if actual != plan.source_mesh or _bounds(shape) != plan.bounds:
        raise RuntimeError("MESH_CONFLICT: native Mesh changed after preparation")
    app, page = doc.Application, doc.ActivePage
    previous_ids = {str(item.StaticID) for item in page.Shapes}
    options = app.CreateStructImportOptions()
    options.MaintainLayers = False
    native_filter = shape.Layer.ImportEx(str(plan.edited_cdr), 0, options)
    native_filter.Finish()
    native_filter = None
    roots = [item for item in page.Shapes if str(item.StaticID) not in previous_ids]
    if len(roots) != 1 or int(roots[0].Type) != 20:
        raise RuntimeError("MESH_IMPORT_FAILED: expected one native Mesh")
    imported = roots[0]
    geo = PageGeometry.read(doc, page)
    if any(abs(a - b) > 0.00011 / geo.factor for a, b in zip(_bounds(imported), plan.expected_bounds)):
        raise RuntimeError("MESH_IMPORT_FAILED: native import changed the placement or bounds")
    copied_node = imported.TreeNode.GetCopy()
    virtual = copied_node.VirtualShape
    virtual.Name = str(shape.Name)
    if not bool(virtual.Virtual) or int(virtual.Type) != 20:
        raise RuntimeError("MESH_IMPORT_FAILED: native temporary Mesh copy is invalid")
    shape.ReplaceWith(virtual)
    imported.Delete()
    copied_node = virtual = imported = roots = None
    gc.collect()
    if str(shape.StaticID) != plan.shape_id:
        raise RuntimeError("MESH_PRESERVATION_FAILED: original object identity changed")
    left, bottom, width, height = plan.expected_bounds
    x, y = geo.public_point(left, bottom + height)
    return {**({"color_model_warnings": list(plan.color_warnings)} if plan.color_warnings else {}),
            "native_mesh_resource": dict(plan.expected_mesh["resource"]),
            "native_mesh_bounds_mm": {"x": x, "y": y, "width": width * geo.factor, "height": height * geo.factor}}


def verify_mesh_node_result(shape, receipt):
    if (shape.get("native_type") != 20
            or shape.get("mesh", {}).get("resource") != receipt["native_mesh_resource"]):
        raise RuntimeError("MESH_READBACK_FAILED: complete native node-edit resource differs from the prepared intent")
    if any(abs(shape["bounds"][key] - value) > 0.00011 for key, value in receipt["native_mesh_bounds_mm"].items()):
        raise RuntimeError("MESH_READBACK_FAILED: native Mesh bounds differ from the complete outer cubic geometry")
