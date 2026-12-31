"""Break, join, reverse and close proofs."""
from __future__ import annotations

from .topology_geometry import (
    _assert_subpath_preserved, _cyclic_equal, _edges, _pt_close, _reversed_edges, _segments_equal,
    _subpath_signature, _verify_join,
)


def _prove_break(before, after, op_dict, pi):
    ni = op_dict["node_index"] - 1
    old_sub = before[pi]
    if old_sub["closed"]:
        if len(after) != len(before):
            raise RuntimeError("TOPOLOGY_FAILED: break on closed path should not change subpath count")
        preserved = 0
        for i in range(len(before)):
            if i != pi:
                _assert_subpath_preserved(before[i], after[i], f"{i+1}")
                preserved += 1
        new_sub = after[pi]
        if new_sub["closed"]:
            raise RuntimeError("TOPOLOGY_FAILED: broken closed subpath did not open")
        n_old = len(old_sub["nodes"])
        exp_nodes = [old_sub["nodes"][(ni + k) % n_old] for k in range(n_old)] + [old_sub["nodes"][ni]]
        if len(new_sub["nodes"]) != len(exp_nodes):
            raise RuntimeError("PATH_MUTATION_FAILED: broken closed path node count mismatch")
        for k in range(len(exp_nodes)):
            if not _pt_close(new_sub["nodes"][k], exp_nodes[k], tol=1e-5):
                raise RuntimeError(f"PATH_MUTATION_FAILED: broken closed path node {k+1} mismatch")
        exp_segs = [old_sub["segments"][(ni + k) % n_old] for k in range(n_old)]
        if len(new_sub["segments"]) != len(exp_segs):
            raise RuntimeError("PATH_MUTATION_FAILED: broken closed path segment count mismatch")
        for k in range(len(exp_segs)):
            if not _segments_equal(new_sub["segments"][k], exp_segs[k]):
                raise RuntimeError(f"PATH_MUTATION_FAILED: broken closed path segment {k+1} mismatch")
        return {
            "op": "curve.node_break",
            "subpath_index": pi + 1,
            "node_index": ni + 1,
            "was_closed": True,
            "now_closed": False,
            "subpaths_count_after": len(after),
            "unselected_subpaths_preserved": preserved,
        }
    else:
        if len(after) != len(before) + 1:
            raise RuntimeError("TOPOLOGY_FAILED: break on open path should split into two subpaths")
        preserved = 0
        for i in range(pi):
            _assert_subpath_preserved(before[i], after[i], f"{i+1}")
            preserved += 1
        for i in range(pi + 1, len(before)):
            _assert_subpath_preserved(before[i], after[i + 1], f"{i+1}")
            preserved += 1
        sub_a, sub_b = after[pi], after[pi + 1]
        if sub_a.get("closed") or sub_b.get("closed"):
            raise RuntimeError("PATH_MUTATION_FAILED: split subpaths must both be open")
        exp_nodes_a = old_sub["nodes"][: ni + 1]
        exp_nodes_b = old_sub["nodes"][ni :]
        if len(sub_a["nodes"]) != len(exp_nodes_a) or any(
            not _pt_close(a, b, tol=1e-5) for a, b in zip(sub_a["nodes"], exp_nodes_a)
        ):
            raise RuntimeError("PATH_MUTATION_FAILED: split subpath A nodes mismatch")
        if len(sub_b["nodes"]) != len(exp_nodes_b) or any(
            not _pt_close(a, b, tol=1e-5) for a, b in zip(sub_b["nodes"], exp_nodes_b)
        ):
            raise RuntimeError("PATH_MUTATION_FAILED: split subpath B nodes mismatch")
        exp_segs_a = old_sub["segments"][:ni]
        exp_segs_b = old_sub["segments"][ni:]
        if len(sub_a["segments"]) != len(exp_segs_a) or any(
            not _segments_equal(a, b) for a, b in zip(sub_a["segments"], exp_segs_a)
        ):
            raise RuntimeError("PATH_MUTATION_FAILED: split subpath A segments mismatch")
        if len(sub_b["segments"]) != len(exp_segs_b) or any(
            not _segments_equal(a, b) for a, b in zip(sub_b["segments"], exp_segs_b)
        ):
            raise RuntimeError("PATH_MUTATION_FAILED: split subpath B segments mismatch")
        return {
            "op": "curve.node_break",
            "subpath_index": pi + 1,
            "node_index": ni + 1,
            "was_closed": False,
            "now_closed": False,
            "subpaths_count_after": len(after),
            "unselected_subpaths_preserved": preserved,
        }


def _prove_join_paths(before, after, op_dict, pi):
    target_pi = op_dict.get("target_subpath_index", pi + 1) - 1
    if pi == target_pi:
        if len(after) != len(before):
            raise RuntimeError("TOPOLOGY_FAILED: join on same subpath should not change subpath count")
        preserved = 0
        for i in range(len(before)):
            if i != pi:
                _assert_subpath_preserved(before[i], after[i], f"{i+1}")
                preserved += 1
        _verify_join(before[pi], before[pi], after[pi], op_dict, True)
        return {
            "op": "curve.nodes_join",
            "subpath_index": pi + 1,
            "closed_same_subpath": True,
            "subpaths_count_after": len(after),
            "unselected_subpaths_preserved": preserved,
        }
    else:
        if len(after) != len(before) - 1:
            raise RuntimeError("TOPOLOGY_FAILED: join between different subpaths should merge them")
        preserved = 0
        # Consume each protected subpath exactly once, even for identical copies.
        remaining = [_subpath_signature(s) for s in after]
        for i, sub in enumerate(before):
            if i in {pi, target_pi}:
                continue
            try:
                remaining.remove(_subpath_signature(sub))
            except ValueError as exc:
                raise RuntimeError(f"PRESERVATION_FAILED: unselected subpath {i+1} changed") from exc
            preserved += 1
        _verify_join(before[pi], before[target_pi], remaining[0], op_dict, False)
        return {
            "op": "curve.nodes_join",
            "subpath_index": pi + 1,
            "target_subpath_index": target_pi + 1,
            "closed_same_subpath": False,
            "subpaths_count_after": len(after),
            "unselected_subpaths_preserved": preserved,
        }


def _prove_reverse(before, after, op_dict, pi):
    if len(after) != len(before):
        raise RuntimeError("TOPOLOGY_FAILED: reverse direction changed subpath count")
    preserved = 0
    for i in range(len(before)):
        if i != pi:
            _assert_subpath_preserved(before[i], after[i], f"{i+1}")
            preserved += 1
    old_sub, new_sub = before[pi], after[pi]
    if len(new_sub["nodes"]) != len(old_sub["nodes"]):
        raise RuntimeError("TOPOLOGY_FAILED: reverse changed node count")
    if old_sub.get("closed") != new_sub.get("closed"):
        raise RuntimeError("TOPOLOGY_FAILED: reverse changed closure")
    expected, actual = _reversed_edges(_edges(old_sub)), _edges(new_sub)
    if not (_cyclic_equal(expected, actual) if old_sub.get("closed") else expected == actual):
        raise RuntimeError("READBACK_FAILED: reversed segment controls do not match")
    return {
        "op": "curve.subpath_reverse",
        "subpath_index": pi + 1,
        "reversed_nodes_count": len(new_sub["nodes"]),
        "before_start_point": old_sub["nodes"][0],
        "after_start_point": new_sub["nodes"][0],
        "unselected_subpaths_preserved": preserved,
    }


def _prove_closure(before, after, op_dict, pi):
    target_closed = bool(op_dict.get("closed", True))
    if len(after) != len(before):
        raise RuntimeError("TOPOLOGY_FAILED: set closed changed subpath count")
    preserved = 0
    for i in range(len(before)):
        if i != pi:
            _assert_subpath_preserved(before[i], after[i], f"{i+1}")
            preserved += 1
    old_sub, new_sub = before[pi], after[pi]
    if new_sub["closed"] != target_closed:
        raise RuntimeError(f"READBACK_FAILED: subpath closed state is {new_sub['closed']}, expected {target_closed}")
    if target_closed:
        m = len(old_sub["nodes"])
        if len(new_sub["nodes"]) != m:
            raise RuntimeError("TOPOLOGY_FAILED: closing subpath changed node count")
        if len(new_sub["segments"]) != m:
            raise RuntimeError("TOPOLOGY_FAILED: closed subpath must have segment count equal to node count")
        matching_shift = None
        for s in range(m):
            if all(_pt_close(new_sub["nodes"][(k + s) % m], old_sub["nodes"][k], tol=1e-5) for k in range(m)):
                matching_shift = s
                break
        if matching_shift is None:
            raise RuntimeError("PATH_MUTATION_FAILED: closed subpath modified or rearranged nodes")
        for k in range(len(old_sub["segments"])):
            new_seg_idx = (k + matching_shift) % m
            if not _segments_equal(old_sub["segments"][k], new_sub["segments"][new_seg_idx], tol=1e-5):
                raise RuntimeError(f"PATH_MUTATION_FAILED: closed subpath modified segment {k+1}")
    else:
        exp_nodes = old_sub["nodes"] + [old_sub["nodes"][0]]
        for k in range(len(exp_nodes)):
            if not _pt_close(new_sub["nodes"][k], exp_nodes[k], tol=1e-5):
                raise RuntimeError(f"PATH_MUTATION_FAILED: opened subpath modified node {k+1}")
        for k in range(len(old_sub["segments"])):
            if not _segments_equal(old_sub["segments"][k], new_sub["segments"][k], tol=1e-5):
                raise RuntimeError(f"PATH_MUTATION_FAILED: opened subpath modified segment {k+1}")
    return {
        "op": "curve.subpath_set_closed",
        "subpath_index": pi + 1,
        "before_closed": old_sub["closed"],
        "after_closed": new_sub["closed"],
        "unselected_subpaths_preserved": preserved,
    }
