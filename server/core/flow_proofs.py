"""Participant and allocation verification."""
from __future__ import annotations
from typing import Any
from core.flow_frames import _normalize_op


def verify_link_frames(
    before: dict[str, Any],
    after: dict[str, Any],
    op: Any = None,
) -> dict[str, Any]:
    """Verify before/after readback states after text.link_frames operation."""
    if before == after:
        raise RuntimeError("NO_OP_FAILED: text.link_frames produced no state change in frame chain")

    if after["chain_length"] != before["chain_length"] + 1:
        raise RuntimeError(
            f"TOPOLOGY_FAILED: Chain length did not increase as expected: "
            f"before={before['chain_length']}, after={after['chain_length']}"
        )

    op_dict = _normalize_op(op)
    target_id = op_dict.get("target_shape_id")

    if target_id is not None:
        target_id_str = str(target_id)
        if after.get("next_shape_id") != target_id_str:
            raise RuntimeError(
                f"TOPOLOGY_FAILED: Source frame next_shape_id is {after.get('next_shape_id')}, expected {target_id_str}"
            )
        if target_id_str not in after.get("chain_shape_ids", []):
            raise RuntimeError(
                f"TOPOLOGY_FAILED: Target shape {target_id_str} not found in after chain_shape_ids {after.get('chain_shape_ids')}"
            )

    # Check chain order: source must precede target
    chain = after.get("chain_shape_ids", [])
    src_id = before["shape_id"]
    if target_id is not None and chain!=[*before['chain_shape_ids'],str(target_id)]:
        raise RuntimeError('TOPOLOGY_FAILED: existing linked frame order changed')
    if src_id in chain and target_id is not None:
        src_idx = chain.index(src_id)
        tgt_idx = chain.index(str(target_id))
        if tgt_idx != src_idx + 1:
            raise RuntimeError(
                f"TOPOLOGY_FAILED: Target {target_id} is at index {tgt_idx}, expected {src_idx + 1} immediately after source {src_id}"
            )

    # Full story text preservation check
    before_story = before.get("story_text", "")
    after_story = after.get("story_text", "")
    if before_story != after_story:
        raise RuntimeError(
            f"TEXT_PRESERVATION_FAILED: Story text content was lost during frame link: "
            f"before_len={len(before_story)}, after_len={len(after_story)}"
        )
    if before.get('text_runs') is not None and before['text_runs']!=after.get('text_runs'):
        raise RuntimeError('TEXT_FORMAT_PRESERVATION_FAILED: linking changed the rich story')

    return {
        "verified": True,
        "op": "text.link_frames",
        "source_shape_id": before["shape_id"],
        "target_shape_id": after.get("next_shape_id"),
        "chain_length": after["chain_length"],
        "chain_shape_ids": after["chain_shape_ids"],
        "story_text_preserved": True,
        "flow_participant_ids": after['chain_shape_ids'],
    }


def verify_unlink_frame(
    before: dict[str, Any],
    after: dict[str, Any],
    op: Any = None,
) -> dict[str, Any]:
    """Verify before/after readback states after text.unlink_frame operation."""
    if before == after:
        raise RuntimeError("NO_OP_FAILED: text.unlink_frame produced no state change in frame chain")

    # Unlinked frame must now be standalone (chain_length == 1, is_first == True, is_last == True)
    if after["chain_length"] != 1 or not after["is_first"] or not after["is_last"]:
        raise RuntimeError(
            f"TOPOLOGY_FAILED: Unlinked frame {after['shape_id']} is still linked: "
            f"chain_length={after['chain_length']}, is_first={after['is_first']}, is_last={after['is_last']}"
        )

    return {
        "verified": True,
        "op": "text.unlink_frame",
        "unlinked_shape_id": before["shape_id"],
        "isolated_shape_id": after["shape_id"],
        "before_chain_length": before["chain_length"],
        "after_chain_length": after["chain_length"],
        "isolated_frame_preserved": True,
    }
