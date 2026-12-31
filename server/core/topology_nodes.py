"""Delete and split proofs."""
from __future__ import annotations

from .topology_geometry import _assert_subpath_preserved, _de_casteljau, _pt_close, _segments_equal


def _prove_delete(before, after, op_dict, pi):
    ni = op_dict["node_index"] - 1
    if len(after) != len(before):
        raise RuntimeError("TOPOLOGY_FAILED: node delete changed subpath count")
    preserved = 0
    for i in range(len(before)):
        if i != pi:
            _assert_subpath_preserved(before[i], after[i], f"{i+1}")
            preserved += 1
    old_sub, new_sub = before[pi], after[pi]
    if len(new_sub["nodes"]) != len(old_sub["nodes"]) - 1:
        raise RuntimeError(
            f"TOPOLOGY_FAILED: node delete did not decrease node count by 1: "
            f"before={len(old_sub['nodes'])}, after={len(new_sub['nodes'])}"
        )
    if len(new_sub["segments"]) != len(old_sub["segments"]) - 1:
        raise RuntimeError(
            f"TOPOLOGY_FAILED: node delete did not decrease segment count by 1: "
            f"before={len(old_sub['segments'])}, after={len(new_sub['segments'])}"
        )
    # Verify unselected nodes in the target subpath with 1e-5 tolerance
    for k in range(ni):
        if not _pt_close(old_sub["nodes"][k], new_sub["nodes"][k], tol=1e-5):
            raise RuntimeError(f"PRESERVATION_FAILED: node {k+1} prior to deleted node changed position")
    for k in range(ni, len(new_sub["nodes"])):
        if not _pt_close(old_sub["nodes"][k + 1], new_sub["nodes"][k], tol=1e-5):
            raise RuntimeError(f"PRESERVATION_FAILED: node {k+2} after deleted node changed position")
    # Protect non-adjacent segments
    if not old_sub.get("closed"):
        for k in range(ni - 1):
            if not _segments_equal(old_sub["segments"][k], new_sub["segments"][k]):
                raise RuntimeError(f"PRESERVATION_FAILED: non-adjacent segment {k+1} corrupted")
        for k in range(ni + 1, len(old_sub["segments"])):
            if not _segments_equal(old_sub["segments"][k], new_sub["segments"][k - 1]):
                raise RuntimeError(f"PRESERVATION_FAILED: non-adjacent segment {k+1} corrupted")
    else:
        for k in range(ni - 1):
            if not _segments_equal(old_sub["segments"][k], new_sub["segments"][k]):
                raise RuntimeError(f"PRESERVATION_FAILED: non-adjacent segment {k+1} corrupted")
        for k in range(ni + 1, len(old_sub["segments"])):
            if not _segments_equal(old_sub["segments"][k], new_sub["segments"][k - 1]):
                raise RuntimeError(f"PRESERVATION_FAILED: non-adjacent segment {k+1} corrupted")
    return {
        "op": "curve.node_delete",
        "subpath_index": pi + 1,
        "deleted_node_index": ni + 1,
        "before_node_count": len(old_sub["nodes"]),
        "after_node_count": len(new_sub["nodes"]),
        "unselected_subpaths_preserved": preserved,
    }


def _prove_split(before, after, op_dict, pi):
    si = op_dict["segment_index"] - 1
    if len(after) != len(before):
        raise RuntimeError("TOPOLOGY_FAILED: segment add node changed subpath count")
    preserved = 0
    for i in range(len(before)):
        if i != pi:
            _assert_subpath_preserved(before[i], after[i], f"{i+1}")
            preserved += 1
    old_sub, new_sub = before[pi], after[pi]
    if len(new_sub["nodes"]) != len(old_sub["nodes"]) + 1:
        raise RuntimeError("TOPOLOGY_FAILED: segment add node did not increase node count by 1")
    if len(new_sub["segments"]) != len(old_sub["segments"]) + 1:
        raise RuntimeError("TOPOLOGY_FAILED: segment add node did not increase segment count by 1")
    inserted_ni = si + 1
    inserted_pt = new_sub["nodes"][inserted_ni]
    for k in range(inserted_ni):
        if not _pt_close(old_sub["nodes"][k], new_sub["nodes"][k], tol=1e-5):
            raise RuntimeError(f"PRESERVATION_FAILED: node {k+1} prior to inserted node changed position")
    for k in range(inserted_ni, len(old_sub["nodes"])):
        if not _pt_close(old_sub["nodes"][k], new_sub["nodes"][k + 1], tol=1e-5):
            raise RuntimeError(f"PRESERVATION_FAILED: node {k+1} after inserted node changed position")
    # Protect non-adjacent segments
    for k in range(si):
        if not _segments_equal(old_sub["segments"][k], new_sub["segments"][k]):
            raise RuntimeError(f"PRESERVATION_FAILED: non-adjacent segment {k+1} prior to split corrupted")
    for k in range(si + 1, len(old_sub["segments"])):
        if not _segments_equal(old_sub["segments"][k], new_sub["segments"][k + 1]):
            raise RuntimeError(f"PRESERVATION_FAILED: non-adjacent segment {k+1} after split corrupted")
    # Verify inserted node position and split segment controls
    old_seg = old_sub["segments"][si]
    p0 = old_sub["nodes"][si]
    p3 = old_sub["nodes"][(si + 1) % len(old_sub["nodes"])]
    offset = float(op_dict.get("offset", 0.5))
    if not 0 < offset < 1:
        raise ValueError("offset must be strictly inside the segment")
    if old_sub.get("closed") != new_sub.get("closed"):
        raise RuntimeError("TOPOLOGY_FAILED: segment split changed closure")
    if int(old_seg.get("type", 0)) == 0:
        if any(s.get("type") != 0 for s in new_sub["segments"][si:si + 2]):
            raise RuntimeError("GEOMETRY_FAILED: line split changed segment type")
        exp_pt = (p0[0] + (p3[0] - p0[0]) * offset, p0[1] + (p3[1] - p0[1]) * offset)
        if not _pt_close(inserted_pt, exp_pt, tol=1e-5):
            raise RuntimeError(f"GEOMETRY_FAILED: inserted node position mismatch: expected {exp_pt}, actual {inserted_pt}")
    else:
        p1 = old_seg["StartingControlPoint"]
        p2 = old_seg["EndingControlPoint"]
        p0123, p01, p012, p123, p23 = _de_casteljau(p0, p1, p2, p3, offset)
        if not _pt_close(inserted_pt, p0123, tol=1e-3):
            raise RuntimeError(f"GEOMETRY_FAILED: inserted node position mismatch: expected {p0123}, actual {inserted_pt}")
        seg1 = new_sub["segments"][si]
        seg2 = new_sub["segments"][si + 1]
        if (
            int(seg1.get("type", 0)) != 1
            or not _pt_close(seg1.get("StartingControlPoint", (0, 0)), p01, tol=2e-4)
            or not _pt_close(seg1.get("EndingControlPoint", (0, 0)), p012, tol=2e-4)
        ):
            raise RuntimeError("GEOMETRY_FAILED: split segment controls mismatch on first split segment")
        if (
            int(seg2.get("type", 0)) != 1
            or not _pt_close(seg2.get("StartingControlPoint", (0, 0)), p123, tol=2e-4)
            or not _pt_close(seg2.get("EndingControlPoint", (0, 0)), p23, tol=2e-4)
        ):
            raise RuntimeError("GEOMETRY_FAILED: split segment controls mismatch on second split segment")
    return {
        "op": "curve.segment_add_node",
        "subpath_index": pi + 1,
        "segment_index": si + 1,
        "inserted_node_index": inserted_ni + 1,
        "inserted_point_mm": inserted_pt,
        "before_node_count": len(old_sub["nodes"]),
        "after_node_count": len(new_sub["nodes"]),
        "unselected_subpaths_preserved": preserved,
    }
