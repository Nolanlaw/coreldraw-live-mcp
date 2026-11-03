"""Scope native APIs that act on Corel's current selection."""
from contextlib import contextmanager


@contextmanager
def selection_scope(doc, target=None):
    previous=list(doc.SelectionRange)
    try:
        if target is not None:target.CreateSelection()
        yield
    finally:
        doc.ClearSelection()
        if previous:
            restored=doc.Application.CreateShapeRange()
            for shape in previous:restored.Add(shape)
            restored.CreateSelection()
