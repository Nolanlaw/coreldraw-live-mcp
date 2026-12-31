"""Bind a batch once and assemble the permissions justified by its native proofs."""
from dataclasses import dataclass, field

from core.advanced_fills import ADVANCED_FILL_OPS
from core.artistic_media_edit import artistic_edit_permissions, artistic_fill_permissions
from core.bitmaps import BITMAP_OPERATION_NAMES
from core.dimensions import DIMENSION_DETACH, verify_dimension_detach
from core.mesh_node_native import MESH_NODE_OP
from core.mesh_placement import MESH_AFFINE_OPS, mesh_affine_parameters
from core.node_topology import CORNER_OP_NAMES, NODE_TOPOLOGY_OP_NAMES, corner_parameters
from core.symbol_verification import symbol_patch_permissions
from core.table_verification import table_patch_permissions
from .targets import _bind_targets, _validate_patch_inputs


@dataclass
class Patch:
    """Keep native ID accounting separate from the graph keyed by final identities."""
    before: dict
    after: dict
    operations: list | tuple
    results: list
    explicit: dict | None
    previous: dict
    current: dict
    original_ids: set
    replacements: dict
    last_source_write: dict = field(default_factory=dict)
    permissions: dict = field(default_factory=dict)
    bitmap_permissions: dict = field(default_factory=dict)
    expected_new: set = field(default_factory=set)
    expected_deleted: set = field(default_factory=set)
    detached_dimensions: set = field(default_factory=set)

    def pairs(self):
        return zip(self.operations, self.results)

    def final_id(self, sid):
        for _ in range(len(self.replacements)):
            if sid not in self.replacements:
                break
            sid = self.replacements[sid]
        return sid

    def allow(self, sid, fields):
        self.permissions.setdefault(sid, set()).update(fields)

    def include(self, permissions):
        for sid, fields in permissions.items():
            self.allow(sid, fields)


def bind_patch(before, after, operations, results, allowed_changes):
    explicit = _validate_patch_inputs(operations, results, allowed_changes)
    previous = {shape["shape_id"]: shape for shape in before["shapes"]}
    current = {shape["shape_id"]: shape for shape in after["shapes"]}
    if len(previous) != len(before["shapes"]) or len(current) != len(after["shapes"]):
        raise RuntimeError("PRESERVATION_FAILED: duplicate shape identities")
    replacements = _bind_targets(previous, current, operations, results)
    patch = Patch(before, after, operations, [], explicit, {}, current, set(previous), replacements)
    for sid, shape in previous.items():
        key = patch.final_id(sid)
        patch.previous[key] = {**shape, 'shape_id': key}
    for row in results:
        sid = patch.final_id(row.get('shape_id'))
        receipt = {**row, 'shape_id': sid}
        patch.results.append(receipt)
        if sid:
            patch.last_source_write[sid] = receipt
    return patch


def _check_mesh_proofs(patch):
    for op, receipt in patch.pairs():
        sid = receipt.get('shape_id')
        if op['op'] not in MESH_AFFINE_OPS or 'mesh_placement' not in patch.previous.get(sid, {}):
            continue
        proof = receipt.get('mesh_affine', {})
        if proof.get('parameters') != mesh_affine_parameters(op):
            raise RuntimeError('READBACK_FAILED: Mesh affine proof does not match requested parameters')
        if ('mesh_final_placement' not in receipt
                or patch.current.get(sid, {}).get('mesh_placement') != receipt['mesh_final_placement']):
            raise RuntimeError('READBACK_FAILED: Mesh placement changed after native batch execution')
        if (receipt['mesh_final_placement'] is not None
                and patch.current[sid].get('rotation_degrees') != receipt.get('mesh_final_angle')):
            raise RuntimeError('READBACK_FAILED: Mesh angle changed after native batch execution')


def _check_corner_proofs(patch):
    for op, receipt in patch.pairs():
        if op['op'] not in CORNER_OP_NAMES:
            continue
        if receipt.get('corner_request') != corner_parameters(op):
            raise RuntimeError('READBACK_FAILED: corner proof does not match requested parameters')
        if 'corner_final_curve' not in receipt:
            raise RuntimeError('READBACK_FAILED: corner final batch geometry is missing')
        shape = patch.current.get(receipt['shape_id'])
        if (shape.get('curve') if shape is not None else None) != receipt['corner_final_curve']:
            raise RuntimeError('READBACK_FAILED: corner geometry changed after native batch execution')


def _layer_permissions(patch):
    master_ids = set(patch.before.get('master_shape_ids', []))
    for op, receipt in patch.pairs():
        if op['op'] not in {'layer.rename', 'layer.delete'}:
            continue
        target_master = op.get('scope') == 'master'
        targets = {sid for sid, shape in patch.previous.items()
                   if shape.get('layer') == op['layer'] and (sid in master_ids) == target_master}
        if op['op'] == 'layer.delete':
            if set(receipt.get('deleted_ids', [])) != targets:
                raise RuntimeError('READBACK_FAILED: deleted layer identities differ from the requested scope')
            patch.expected_deleted.update(targets)
        else:
            for sid in targets:
                if patch.current.get(sid, {}).get('layer') != op['name']:
                    raise RuntimeError('READBACK_FAILED: renamed layer object membership differs')
                patch.allow(sid, {'layer'})


def initialize_proofs(patch):
    _check_mesh_proofs(patch)
    _check_corner_proofs(patch)
    args = patch.previous, patch.current, patch.operations, patch.results
    for prove in (symbol_patch_permissions, table_patch_permissions, artistic_edit_permissions):
        permissions, created, deleted = prove(*args)
        patch.expected_new.update(created)
        patch.expected_deleted.update(deleted)
        patch.include(permissions)
    patch.include(artistic_fill_permissions(*args))
    _layer_permissions(patch)
    for op, receipt in patch.pairs():
        if op['op'] == DIMENSION_DETACH:
            patch.detached_dimensions.add(receipt['shape_id'])
            patch.include(verify_dimension_detach(patch.previous, patch.current, receipt))


def operation_fields():
    """Base permissions only. Resource and hierarchy checks justify derived fields."""
    geometry = {'bounds', 'curve', 'display_curve', 'native_shape'}
    fill = {'fill', 'fill_details'}
    mesh = {'mesh', 'mesh_placement', 'bounds'}
    return {
        'fill.create_mesh': mesh | fill | {'type', 'native_type', 'display_curve', 'native_shape', 'curve', 'node_count'},
        'fill.set_mesh_grid': mesh,
        'fill.set_mesh_transparency': {'mesh'},
        MESH_NODE_OP: mesh,
        **{name: fill for name in ADVANCED_FILL_OPS},
        **{name: {'bounds', 'curve', 'node_count'} for name in NODE_TOPOLOGY_OP_NAMES},
        **{name: {'bounds', 'bitmap'} for name in BITMAP_OPERATION_NAMES - {'bitmap.rasterize_vector'}},
        'text.set_content': {'text', 'bounds', 'text_overflow', 'text_runs', 'text_flow'},
        'text.set_style': {'text_style', 'bounds', 'text_overflow', 'text_runs', 'text_flow'},
        'shape.move': geometry,
        'shape.resize': geometry,
        'shape.set_bounds': geometry,
        'shape.rotate': geometry | {'rotation_degrees'},
        'curve.set_paths': {'bounds', 'curve', 'node_count'},
        'curve.node_move': {'bounds', 'curve'},
        'curve.node_set_type': {'bounds', 'curve'},
        'effect.create_contour': {'effects'},
        'effect.create_blend': {'effects'},
        'effect.create_lens': {'effects', 'fill'},
        'effect.create_extrude': {'effects'},
        'effect.create_envelope': {'effects', 'bounds', 'curve'},
        'effect.create_shadow': {'effects'},
        **{name: {'effects', 'bounds', 'curve', 'display_curve'} for name in
           ('effect.create_push_pull', 'effect.create_zipper', 'effect.create_twister', 'effect.create_perspective')},
        'fill.set_rgb': fill,
        'fill.set_cmyk': fill,
        'fill.remove': fill,
        'fill.set_gradient': fill,
        'transparency.set_uniform': {'transparency'},
        'transparency.remove': {'transparency'},
        'outline.set': {'outline'},
        'shape.flip': geometry | {'rotation_degrees', 'flipped_horizontal', 'flipped_vertical'},
        'shape.skew': geometry | {'rotation_degrees'},
        'shape.align': geometry,
        'connector.set_ports': {'bounds', 'connection'},
        'shape.move_to_layer': {'layer'},
    }
