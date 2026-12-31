"""Compile the validated, ordered drawing intent without accessing native state."""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Literal

from core import contracts
from core.artistic_media import ARTISTIC_CREATE
from core.journal import canonical
from core.symbols import SYMBOL_OP_NAMES


@dataclass(frozen=True, slots=True)
class TargetRef:
    kind: Literal["static_id", "target", "virtual"]
    value: str
    resolved_id: str | None = None


@dataclass(frozen=True, slots=True)
class CompiledOp:
    index: int
    op: str
    payload: dict
    target_ref: TargetRef | None
    creates_name: str | None
    deletes_ref: TargetRef | None
    family: str
    references: tuple[TargetRef, ...] = ()


@dataclass(frozen=True, slots=True)
class CompiledBatch:
    operations: tuple[dict, ...]
    compiled_ops: tuple[CompiledOp, ...]
    read_set: frozenset[str]
    write_set: frozenset[str]
    created_names: frozenset[str]
    deleted_refs: frozenset[str]
    op_families: frozenset[str]
    allowed_changes: list[dict] | None
    validated: bool = True
    batch_digest: str = ""

    def check_integrity(self):
        # Native adapters require normal JSON dicts/lists. Fail closed if a
        # nested value was changed after validation or preflight.
        if not self.validated or self.batch_digest != _digest(self.operations, self.allowed_changes):
            raise ValueError("Compiled batch changed after validation")

    def final_intent_summary(self) -> tuple[CompiledOp, ...]:
        """Last absolute assignment in each contiguous run, for inspection only."""
        summary = []
        for item in self.compiled_ops:
            if (summary and item.op in _ASSIGNMENTS and summary[-1].op == item.op
                    and summary[-1].references == item.references):
                summary[-1] = item
            else:
                summary.append(item)
        return tuple(summary)


_ASSIGNMENTS = frozenset({"shape.move", "shape.resize", "shape.set_bounds", "fill.set_rgb",
                          "fill.set_cmyk", "fill.remove", "transparency.set_uniform"})
_SECONDARY = ("source_id", "target_id", "reference_id", "other_shape_id", "template_id",
              "container_id", "target_shape_id", "path_shape_id", "path_target")
_CREATORS = SYMBOL_OP_NAMES | {"connector.create", "shape.group", "bitmap.import", "shape.duplicate",
                               "bitmap.rasterize_vector", "shape.boolean", "bitmap.trace",
                               "table.create", ARTISTIC_CREATE}


def creates_shape(name):
    return name.startswith(("shape.create_", "text.create_", "dimension.create_")) or name in _CREATORS


def _digest(operations, allowed_changes):
    body = canonical({"operations": operations, "allowed_changes": allowed_changes})
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def _allowed_changes(items):
    if items is None:
        return None
    if not isinstance(items, list):
        raise ValueError("allowed_changes must be a list")
    result = []
    for item in items:
        if (not isinstance(item, dict) or set(item) != {"object_id", "properties"}
                or not isinstance(item["object_id"], str) or not item["object_id"].strip()
                or not isinstance(item["properties"], (list, set))
                or any(not isinstance(p, str) or not p.strip() for p in item["properties"])):
            raise ValueError("allowed_changes requires only object_id and properties containing nonempty strings")
        fields = item["properties"]
        result.append({"object_id": item["object_id"],
                       "properties": sorted(fields) if isinstance(fields, set) else list(fields)})
    return result


def _references(op, created):
    sid, target = op.get("shape_id"), op.get("target")
    if sid is not None:
        if target in created:
            raise ValueError("TARGET_CONFLICT: shape_id and target refer to different objects")
        if sid in created:
            raise ValueError(f"Shape ID not found on active page: {sid}")
        yield TargetRef("static_id", sid, sid)
    # Even numeric targets can be names. Only ShapeIndex can compare two
    # native selectors, account for replacements, and prove their identity.
    if target is not None:
        yield TargetRef("virtual" if target in created else "target", target)
    for key in _SECONDARY:
        value = op.get(key)
        if value is not None:
            if key == "path_shape_id":
                yield TargetRef("static_id", value, value)
            else:
                yield TargetRef("virtual" if value in created else "target", value)
    for value in op.get("shape_ids", ()):
        yield TargetRef("virtual" if value in created else "target", value)
    if op["op"].startswith("dimension."):
        for point in op.values():
            if isinstance(point, dict) and "shape_id" in point:
                yield TargetRef("static_id", point["shape_id"], point["shape_id"])


def compile_batch(operations, *, allowed_changes=None, prevalidated=False) -> CompiledBatch:
    if isinstance(operations, CompiledBatch):
        if allowed_changes is not None and allowed_changes != operations.allowed_changes:
            raise ValueError("allowed_changes differs from the compiled batch")
        operations.check_integrity()
        return operations
    if prevalidated:
        if not isinstance(operations, (list, tuple)) or not 1 <= len(operations) <= 250:
            raise ValueError("A batch needs 1..250 operations")
        normalized = tuple(operations)
    else:
        normalized = tuple(contracts.validate_batch(operations))
    allowed = _allowed_changes(allowed_changes)
    reads, writes, created, deleted = set(), set(), set(), set()
    compiled = []
    for i, op in enumerate(normalized):
        name = op["op"]
        family = "page" if name in {"add_page", "append_page"} else name.partition(".")[0]
        refs = tuple(_references(op, created))
        primary = refs[0] if op.get("target") or op.get("shape_id") else None
        for ref in refs:
            if ref.value in deleted:
                raise ValueError(f"Target was deleted earlier in this batch: {ref.value}")
            reads.add(ref.value)
        if primary:
            writes.add(primary.value)
        if name in {"shape.group", "powerclip.add", "text.link_frames", "text.fit_to_path"}:
            writes.update(ref.value for ref in refs)
        alias = (op.get("name") or None) if creates_shape(name) else None
        if alias:
            if alias in created:
                raise ValueError(f"New object names must be unique within the page: {alias}")
            created.add(alias)
            writes.add(alias)
        deletion = primary if name == "shape.delete" else None
        if deletion:
            deleted.update(ref.value for ref in refs)
        compiled.append(CompiledOp(i, name, op, primary, alias, deletion, family, refs))
    return CompiledBatch(normalized, tuple(compiled), frozenset(reads), frozenset(writes),
                         frozenset(created), frozenset(deleted), frozenset(c.family for c in compiled),
                         allowed, batch_digest=_digest(normalized, allowed))
