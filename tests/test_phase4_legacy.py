"""A curve exposing a Text property is still a curve."""
import sys
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
from tools import document, engineering, preflight
from test_operations import Document, Shape, Text


@pytest.fixture
def mixed(monkeypatch):
    doc = Document()
    doc.SaveAs = doc.Import = lambda path: None
    doc.Close = lambda: None
    for kind in (3, 6):
        obj = Shape(kind, kind, 0, 0, 20, 20)
        obj.Name = "title_project_name"
        obj.Text = Text("before")
        obj.Text.Story = "before"
        obj.Text.Overflows = True
        doc.ActivePage.Shapes.values.append(obj)
    app = NS(ActiveDocument=doc, OpenDocument=lambda _: doc)
    conn = NS(status=NS(connected=True), app=app, safe_call=lambda f: dict(success=True, result=f()))
    for module in (document, engineering, preflight):
        monkeypatch.setattr(module, "get_connection", lambda: conn)
    return doc.ActivePage.Shapes.values


def test_inventory_uses_native_text_type(mixed):
    assert document.get_document_info().data["text_shapes_count"] == 1
    assert [r["shape_id"] for r in document.list_all_text_shapes().data["shapes"]] == ["6"]


def test_overflow_only_reads_text(mixed):
    result = preflight.check_text_overflow_all()
    assert [r["shape_id"] for r in result.data["overflow_items"]] == ["6"]


def test_missing_fonts_ignores_curve_text_properties(mixed):
    preflight.get_connection().app.Fonts = NS(Count=1, Item=lambda _: NS(Name="Installed"))
    for shape in mixed:
        shape.Text.FontProperties = NS(Name=f"Font {shape.StaticID}")
    result = preflight.check_missing_fonts()
    assert result.success and result.data["missing_fonts"] == ["Font 6"]


def test_title_fields_on_other_pages_only_write_text(mixed, tmp_path):
    doc = engineering.get_connection().app.ActiveDocument
    doc.AddPages()
    template = tmp_path / "title.cdr"
    template.touch()
    result = engineering.populate_title_block(str(template), project_name="updated")
    assert result.success, result.error
    assert [item.Text.Story for item in mixed] == ["before", "updated"]


@pytest.mark.parametrize("assemble", [False, True])
def test_title_only_writes_text(mixed, tmp_path, assemble):
    path = str(tmp_path / "drawing.cdr")
    Path(path).touch()
    if assemble:
        result = engineering.assemble_engineering_drawing(path, path, path, {"project_name": "updated"})
    else:
        result = engineering.populate_title_block(path, project_name="updated")
    assert result.success, result.error
    assert [item.Text.Story for item in mixed] == ["before", "updated"]
