# Modified for the CorelDRAW 2019 local fork; see CHANGELOG.md.
"""Page-local shape traversal, target resolution and scalar readback."""
from __future__ import annotations

from typing import Any

from core.native_identity import _same_native


def _safe_attr(obj: Any, name: str, default: Any = None):
    # Even AttributeError from a native protection or containment read must
    # propagate. Optional attributes on plain objects can use getattr's default.
    if name in {"Locked", "Editable", "PowerClip"} and hasattr(obj, "_oleobj_"):
        return getattr(obj, name)
    try:
        return getattr(obj, name, default)
    except Exception:
        return default


def _walk_bindings(shapes, parent_path=None):
    """Read each native ID once, including those needed for ancestry."""
    for shape in shapes:
        sid = str(shape.StaticID)
        path = parent_path or []
        yield shape, path, sid
        children = _safe_attr(shape, "Shapes")
        if children is not None and int(children.Count):
            yield from _walk_bindings(children, [*path, sid])
        clip = _safe_attr(shape, "PowerClip")
        if clip is not None:
            contents = _safe_attr(clip, "Shapes")
            if contents is not None and int(contents.Count):
                yield from _walk_bindings(contents, [*path, sid, "powerclip"])


def _walk_shapes(shapes, parent_path=None):
    for shape, path, _ in _walk_bindings(shapes, parent_path):
        yield shape, path


def _at(collection, number):
    """Corel's one-based collections and plain offline sequences."""
    if callable(collection):
        return collection(number)
    if hasattr(collection, "Item"):
        return collection.Item(number)
    return collection[number - 1]


class ShapeIndex:
    def __init__(self, page):
        self._page = page
        self._prepared = None
        self.page_number = int(getattr(page, "Index", 1))
        self._positions = {}
        self.by_id = {}
        self.duplicate_ids: dict[str, list[Any]] = {}
        self.by_name = {}
        self.replacements = {}
        self.parent_paths = {}
        self.bound_names = {}
        for shape, parent, sid in _walk_bindings(page.Shapes):
            self._add(shape, parent, sid)

    def add(self, shape, parent=None):
        self._prepared = None
        self._add(shape, parent or [], str(shape.StaticID))

    def _add(self, shape, parent, sid):
        repeated = sid in self.by_id
        if repeated:
            previous = self.by_id[sid]
            known = self.duplicate_ids.get(sid, (previous,))
            if not any(_same_native(other, shape) for other in known):
                self.duplicate_ids.setdefault(sid, [previous]).append(shape)
        elif not parent:
            self._positions[sid] = len(self._positions) + 1
        # Keep the original last-seen lookup for read-only inspection.
        self.by_id[sid] = shape
        self.parent_paths[sid] = parent
        name = str(_safe_attr(shape, "Name", "") or "")
        if name:
            matches = self.by_name.setdefault(name, [])
            if not repeated or not any(_same_native(other, shape) for other in matches):
                matches.append(shape)

    def has_duplicate_ids(self) -> bool:
        return bool(self.duplicate_ids)

    def validate_unique_ids(self) -> None:
        """Reject ambiguous targets at write preflight, before any native edit."""
        if self.duplicate_ids:
            page = _safe_attr(self._page, "Index", "unknown")
            details = ", ".join(
                f"{sid} ({len(shapes)} shapes)" for sid, shapes in self.duplicate_ids.items()
            )
            raise ValueError(f"Duplicate StaticID on page {page}: {details}")

    def validate_bindings(self):
        """Check a caller-supplied index once, before opening a command group."""
        self.validate_unique_ids()
        by_id, paths = self.by_id, self.parent_paths
        seen = {}
        stale = False
        for shape, parent, sid in _walk_bindings(self._page.Shapes):
            previous = seen.get(sid)
            if previous is not None and previous is not shape and not _same_native(previous, shape):
                self.duplicate_ids[sid] = [previous, shape]
                self.validate_unique_ids()
            bound = by_id.get(sid)
            if (bound is not shape and not _same_native(bound, shape)) or paths[sid] != parent:
                stale = True
            seen[sid] = shape
        # Finish the walk even when stale so a late duplicate is still diagnosed.
        if stale or len(seen) != len(by_id):
            raise ValueError("Stale shape index before preflight")

    def bind_names(self, selectors):
        # A later native creation may allocate an ID equal to a numeric name.
        # Keep the original binding even when a structural edit refreshes by_name.
        self.bound_names = {
            key: str(self.by_name[key][0].StaticID) for key in selectors
            if key not in self.by_id and key not in self.replacements
            and key in self.by_name and len(self.by_name[key]) == 1
        }

    def refresh(self, fresh):
        """Adopt a verified native edit. Never silently rebind a surviving ID."""
        self._prepared = None
        fresh.validate_unique_ids()
        for sid in self.by_id.keys() & fresh.by_id.keys():
            if not _same_native(self.by_id[sid], fresh.by_id[sid]):
                raise ValueError(f"Stale shape identity after native edit: {sid}")
        self.by_id = fresh.by_id
        self.by_name = fresh.by_name
        self.parent_paths = fresh.parent_paths
        self._positions = fresh._positions
        self.duplicate_ids = fresh.duplicate_ids

    def _member(self, shape, sid):
        # Ordinals are hints only. Native creation, grouping or ordering can
        # move a surviving target. Fall back to a walk for moved/nested shapes.
        shapes = self._page.Shapes
        position = self._positions.get(sid)
        if position is not None:
            try:
                current = _at(shapes, position)
            except (IndexError, KeyError, TypeError):
                current = None
            if _same_native(current, shape) and str(current.StaticID) == sid:
                return True
        return any(key == sid and _same_native(candidate, shape)
                   for candidate, _, key in _walk_bindings(shapes))

    def require_live(self, shape, selector=None):
        """Reconcile the original binding with the current native collection."""
        sid = str(shape.StaticID)
        if not _same_native(self.by_id.get(sid), shape) or not self._member(shape, sid):
            raise ValueError(f"Stale shape identity on bound page: {sid}")
        if selector in self.bound_names:
            if self._current_id(self.bound_names[selector]) != sid or str(shape.Name) != selector:
                raise ValueError(f"Target name changed since preflight: {selector}")
        elif selector is not None and self._current_id(selector) != sid:
            raise ValueError(f"Stale target selector: {selector}")
        if _safe_attr(shape, "Locked", False) or not _safe_attr(shape.Layer, "Editable", True):
            raise ValueError(f"Target or layer is locked: {sid}")

    def _current_id(self, target):
        target = str(target)
        if target not in self.replacements:
            return target
        seen = set()
        while target in self.replacements:
            if target in seen:
                raise ValueError("Cyclic shape replacements")
            seen.add(target)
            target = str(self.replacements[target])
        return target

    def resolve_by_id(self, shape_id):
        sid = self._current_id(shape_id)
        if sid not in self.by_id:
            # Preserve the legacy diagnostic without resolving an ID as a name.
            hint = " (Ambiguous shape name)" if len(self.by_name.get(sid, ())) > 1 else ""
            raise ValueError(f"Shape ID not found on active page: {shape_id}{hint}")
        return self.by_id[sid]

    def resolve_by_target(self, target):
        target = str(target)
        if target in self.replacements:
            return self.resolve_by_id(target)
        if target in self.by_id:
            return self.by_id[target]
        matches = self.by_name.get(target, [])
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            raise ValueError(f"Ambiguous shape name on active page: {target}")
        raise ValueError(f"Shape not found on active page: {target}")

    def resolve(self, target):
        return self.resolve_by_target(target)

    def resolve_op_target(self, op, virtual=None):
        sid, target = op.get("shape_id"), op.get("target")
        shape = self.resolve_by_id(sid) if sid is not None else None
        if target is None:
            return shape
        try:
            other = (virtual[target] if virtual is not None and target in virtual
                     else self.resolve_by_target(target))
        except ValueError as exc:
            if sid is None:
                raise
            raise ValueError("TARGET_CONFLICT: shape_id and target refer to different objects") from exc
        if shape is not None and (other is None or str(shape.StaticID) != str(other.StaticID)):
            raise ValueError("TARGET_CONFLICT: shape_id and target refer to different objects")
        return other if shape is None else shape


def _rounded(value):
    return round(float(value), 5)


def _color(color):
    if color is None:
        return None
    result = {}
    for name in ("Type", "Name", "RGBRed", "RGBGreen", "RGBBlue", "CMYKCyan", "CMYKMagenta", "CMYKYellow", "CMYKBlack"):
        value = _safe_attr(color, name)
        if isinstance(value, (str, int, float)):
            result[name] = value
    return result or None
