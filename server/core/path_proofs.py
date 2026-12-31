"""Transitions and patch proofs."""
from __future__ import annotations
import math
from typing import Any
from core.path_readback import _normalize_op


def verify_fit_to_path(
    before: dict[str, Any],
    after: dict[str, Any],
    op: Any = None,
) -> dict[str, Any]:
    """Verify before/after readback states after text.fit_to_path."""
    if before.get("is_on_path") is True and after.get("is_on_path") is True and before == after:
        raise RuntimeError("NO_OP_FAILED: text.fit_to_path produced no state change")

    if not after.get("is_on_path"):
        raise RuntimeError("TOPOLOGY_FAILED: Shape is not on path after text.fit_to_path")

    # Verify text content preservation
    before_text = before.get("text_content", "")
    after_text = after.get("text_content", "")
    if before_text != after_text:
        raise RuntimeError(
            f"TEXT_PRESERVATION_FAILED: Text content lost during fit_to_path: "
            f"before={before_text!r}, after={after_text!r}"
        )

    norm_op = _normalize_op(op) if op is not None else {}
    expected_path_id = norm_op.get("path_shape_id", norm_op.get("path_target"))
    if expected_path_id:
        if str(after["path_shape_id"]) != str(expected_path_id):
            raise RuntimeError(
                f"TOPOLOGY_FAILED: Path shape ID mismatch: expected {expected_path_id}, got {after.get('path_shape_id')}"
            )

    # Verify requested options
    for opt_name in ("orientation", "placement", "quadrant", "vert_placement"):
        expected_val = norm_op.get(opt_name)
        if expected_val is not None and after.get(opt_name) != expected_val:
            raise RuntimeError(
                f"OPTION_MISMATCH: {opt_name} mismatch: expected {expected_val!r}, got {after.get(opt_name)!r}"
            )

    if "place_on_other_side" in norm_op and norm_op["place_on_other_side"] is not None:
        exp_side = bool(norm_op["place_on_other_side"])
        if after.get("place_on_other_side") != exp_side:
            raise RuntimeError(
                f"OPTION_MISMATCH: place_on_other_side mismatch: expected {exp_side}, got {after.get('place_on_other_side')}"
            )

    exp_dist = norm_op.get("distance_from_path_mm", norm_op.get("distance_from_path"))
    if exp_dist is not None:
        if after.get("distance_from_path_mm") is None:
            raise RuntimeError("OPTION_MISMATCH: distance_from_path_mm requested but missing in after state")
        if not math.isclose(after["distance_from_path_mm"], float(exp_dist), abs_tol=1e-3):
            raise RuntimeError(
                f"OPTION_MISMATCH: distance_from_path_mm mismatch: expected {exp_dist}, got {after.get('distance_from_path_mm')}"
            )

    exp_off = norm_op.get("offset_mm", norm_op.get("offset"))
    if exp_off is not None:
        if after.get("offset_mm") is None:
            raise RuntimeError("OPTION_MISMATCH: offset_mm requested but missing in after state")
        if not math.isclose(after["offset_mm"], float(exp_off), abs_tol=1e-3):
            raise RuntimeError(
                f"OPTION_MISMATCH: offset_mm mismatch: expected {exp_off}, got {after.get('offset_mm')}"
            )

    return {
        "verified": True,
        "text_shape_id": after.get("text_shape_id"),
        "path_shape_id": after.get("path_shape_id"),
        "text_preserved": True,
    }


def verify_path_options(
    before: dict[str, Any],
    after: dict[str, Any],
    op: Any = None,
) -> dict[str, Any]:
    """Verify before/after readback states after text.path_options."""
    if before == after:
        raise RuntimeError("NO_OP_FAILED: text.path_options produced no state change")

    if not after.get("is_on_path"):
        raise RuntimeError("TOPOLOGY_FAILED: Shape is not on path after text.path_options")

    # Verify text preservation
    before_text = before.get("text_content", "")
    after_text = after.get("text_content", "")
    if before_text != after_text:
        raise RuntimeError(
            f"TEXT_PRESERVATION_FAILED: Text content lost during path_options: "
            f"before={before_text!r}, after={after_text!r}"
        )

    norm_op = _normalize_op(op) if op is not None else {}
    for opt_name in ("orientation", "placement", "quadrant", "vert_placement"):
        expected_val = norm_op.get(opt_name)
        if expected_val is not None and after.get(opt_name) != expected_val:
            raise RuntimeError(
                f"OPTION_MISMATCH: {opt_name} mismatch: expected {expected_val!r}, got {after.get(opt_name)!r}"
            )

    if "place_on_other_side" in norm_op and norm_op["place_on_other_side"] is not None:
        exp_side = bool(norm_op["place_on_other_side"])
        if after.get("place_on_other_side") != exp_side:
            raise RuntimeError(
                f"OPTION_MISMATCH: place_on_other_side mismatch: expected {exp_side}, got {after.get('place_on_other_side')}"
            )

    exp_dist = norm_op.get("distance_from_path_mm", norm_op.get("distance_from_path"))
    if exp_dist is not None:
        if after.get("distance_from_path_mm") is None:
            raise RuntimeError("OPTION_MISMATCH: distance_from_path_mm requested but missing in after state")
        if not math.isclose(after["distance_from_path_mm"], float(exp_dist), abs_tol=1e-3):
            raise RuntimeError(
                f"OPTION_MISMATCH: distance_from_path_mm mismatch: expected {exp_dist}, got {after.get('distance_from_path_mm')}"
            )

    exp_off = norm_op.get("offset_mm", norm_op.get("offset"))
    if exp_off is not None:
        if after.get("offset_mm") is None:
            raise RuntimeError("OPTION_MISMATCH: offset_mm requested but missing in after state")
        if not math.isclose(after["offset_mm"], float(exp_off), abs_tol=1e-3):
            raise RuntimeError(
                f"OPTION_MISMATCH: offset_mm mismatch: expected {exp_off}, got {after.get('offset_mm')}"
            )

    return {
        "verified": True,
        "text_shape_id": after.get("text_shape_id"),
        "path_shape_id": after.get("path_shape_id"),
        "text_preserved": True,
    }


def verify_detach_from_path(
    before: dict[str, Any],
    after: dict[str, Any],
    op: Any = None,
) -> dict[str, Any]:
    """Verify before/after readback states after text.detach_from_path."""
    if after.get("is_on_path") is True:
        raise RuntimeError("TOPOLOGY_FAILED: Shape is still on path after detach_from_path")

    before_text = before.get("text_content", "")
    after_text = after.get("text_content", "")
    if before_text != after_text:
        raise RuntimeError(
            f"TEXT_PRESERVATION_FAILED: Text content lost during detach: "
            f"before={before_text!r}, after={after_text!r}"
        )

    return {
        "verified": True,
        "text_shape_id": after.get("text_shape_id", before.get("text_shape_id")),
        "detached": True,
        "text_preserved": True,
    }


def verify_text_path_patch(old,new,old_path,new_path,op,receipt):
    """Bind local intent to both participants in the complete transaction snapshot."""
    from copy import deepcopy
    import re
    sid=old['shape_id'];pid=old_path['shape_id'];name=op['op']
    if set(receipt.get('text_path_participant_ids',[]))!={sid,pid}:
        raise RuntimeError('PRESERVATION_FAILED: unexpected text-path participant')
    def state(shape):
        effects=shape.get('effects',[])
        if not effects:return {'is_on_path':False,'text_content':shape['text'],'native_text_type':shape['text_native_type']}
        if len(effects)!=1 or effects[0].get('native_type')!=3 or not effects[0].get('modeled'):
            raise RuntimeError('READBACK_FAILED: expected one fully modeled text-path effect')
        value=effects[0]['text_path']
        if value['text_shape_id']!=sid or value['path_shape_id']!=pid or value['shape_id']!=sid or value['text_content']!=shape['text']:
            raise RuntimeError('READBACK_FAILED: text-path relationship differs from the native objects')
        return value
    before=state(old);after=state(new)
    if old['text']!=new['text'] or old.get('text_flow') or new.get('text_flow'):
        raise RuntimeError('TEXT_PRESERVATION_FAILED: path edit changed artistic text or its type')
    expected_type=0 if name=='text.detach_from_path' else 2
    if new.get('text_native_type')!=expected_type or receipt.get('native_text_type')!=expected_type:
        raise RuntimeError('READBACK_FAILED: fitted or detached native text type differs')
    from core.flow_runs import rich_text_difference
    rich_difference=rich_text_difference(old['text_runs'],new['text_runs'])
    if rich_difference is not None:
        raise RuntimeError('TEXT_FORMAT_PRESERVATION_FAILED: path edit changed actual glyph formatting: '+str(rich_difference))
    for shape,fitted in ((old_path,before['is_on_path']),(new_path,after['is_on_path'])):
        effects=shape.get('effects',[])
        expected=[{'index':1,'native_type':3,'text_shape_id':sid,'path_shape_id':pid}]
        if fitted:
            if len(effects)!=1 or effects[0].get('native_type')!=4 or not effects[0].get('modeled') or effects[0].get('text_path_controls')!=expected:
                raise RuntimeError('READBACK_FAILED: controlling path has unexpected labels or effects')
        elif effects:raise RuntimeError('PRESERVATION_FAILED: free path has unexpected effects')
    if name=='text.fit_to_path':verify_fit_to_path(before,after,{**op,'path_shape_id':pid})
    elif name=='text.path_options':
        verify_path_options(before,after,op)
        protected=deepcopy(before)
        fields={'orientation':('orientation','orientation_native'),'placement':('placement','placement_native'),
            'quadrant':('quadrant','quadrant_native'),'vert_placement':('vert_placement','vert_placement_native'),
            'distance_from_path_mm':('distance_from_path_mm','vert_placement','vert_placement_native'),
            'offset_mm':('offset_mm',),'place_on_other_side':('place_on_other_side',)}
        for argument,keys in fields.items():
            if argument in op:
                for key in keys:protected[key]=after[key]
        if protected!=after:raise RuntimeError('PRESERVATION_FAILED: an unrequested path option changed')
    else:
        if not before['is_on_path']:raise RuntimeError('READBACK_FAILED: detached source was not fitted')
        verify_detach_from_path(before,after,op)
    for shape,value in ((old,before),(new,after)):
        key='text_path_before' if shape is old else 'text_path_after'
        for field in ('is_on_path','text_content','native_text_type'):
            if receipt[key].get(field)!=value.get(field):
                raise RuntimeError('READBACK_FAILED: path receipt differs from the final snapshot')
    old_frame=old.get('native_styles',{}).get('frame',{})
    new_frame=new.get('native_styles',{}).get('frame',{})
    wanted=deepcopy(old_frame)
    # v21 materializes an artistic text's inactive auto column width during
    # fitting. All other frame parameters and every glyph style stay exact.
    if name=='text.fit_to_path' and old_frame.get('columns')=='auto,0':
        column=new_frame.get('columns','')
        if not re.fullmatch(r'[1-9][0-9]*,0',column):
            raise RuntimeError('READBACK_FAILED: invalid materialized artistic text column')
        wanted['columns']=column
    if wanted!=new_frame:raise RuntimeError('PRESERVATION_FAILED: path edit changed protected text frame style')
