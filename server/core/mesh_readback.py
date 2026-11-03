"""Read complete native Mesh payloads through isolated Corel shape documents."""
import gc
from pathlib import Path
import tempfile
from zipfile import ZipFile

from core.cdr_mesh import read_mesh_sections


def read_mesh_resources(shapes):
    """Save only owned copies, preserving the source file and document state.

    This follows the already verified CreateDocumentFrom(True) resource route.
    The serialized frame belongs to the isolated native Mesh representation;
    node coordinates are explicitly internal, rather than claimed as page XY.
    """
    shapes = list(shapes)
    if not shapes:
        return {}
    app = shapes[0].Application
    active = app.ActiveDocument
    page = active.ActivePage
    identity = (str(active.FilePath), str(active.Name), bool(active.Dirty))
    root = Path(__file__).resolve().parents[2] / "output/.pattern-readback"
    root.mkdir(parents=True, exist_ok=True)
    result = {}
    scratch = None
    try:
        with tempfile.TemporaryDirectory(prefix="mesh-", dir=root) as folder:
            for number, shape in enumerate(shapes):
                if int(shape.Type) != 20:
                    raise ValueError("MESH_READBACK_FAILED: source is not a native Mesh")
                sid = str(shape.StaticID)
                try:
                    scratch = shape.CreateDocumentFrom(True)
                    path = Path(folder) / f"mesh-{number}.cdr"
                    scratch.SaveAs(str(path), app.CreateStructSaveAsOptions())
                    with ZipFile(path) as archive:
                        meshes = read_mesh_sections(archive)
                    if len(meshes) != 1:
                        raise RuntimeError("MESH_READBACK_FAILED: isolated copy is not a unique native Mesh")
                    meshes[0]["coordinate_space"] = "mesh_internal_native"
                    result[sid] = meshes[0]
                finally:
                    gc.collect()
                    if scratch is not None:
                        scratch.Dirty = False
                        scratch.Close()
                        scratch = None
                    gc.collect()
                    active.Activate()
                    page.Activate()
        if identity != (str(active.FilePath), str(active.Name), bool(active.Dirty)):
            raise RuntimeError("MESH_READBACK_FAILED: source identity or Dirty state changed")
        return result
    finally:
        if scratch is not None:
            scratch.Dirty = False
            scratch.Close()
        active.Activate()
        page.Activate()
