"""Ordered patch verification. Propagate the first failing proof to the caller."""
from .final import verify_final
from .hierarchy import expand_hierarchy, verify_target
from .preservation import verify_preservation
from .proofs import bind_patch, initialize_proofs, operation_fields
from .resources import verify_resources


def check_patch(before, after, operations, results, allowed_changes=None):
    """Verify changed fields and preservation of every non-target object."""
    patch = bind_patch(before, after, operations, results, allowed_changes)
    initialize_proofs(patch)
    field_map = operation_fields()
    # Check each operation's resource and subtree proofs together, in receipt order.
    for index, (op, receipt) in enumerate(patch.pairs()):
        fields = field_map.get(op['op'], set())
        verify_resources(patch, op, receipt, fields)
        verify_target(patch, index, op, receipt, fields)
    expand_hierarchy(patch)
    report = verify_preservation(patch)
    verify_final(patch)
    return report
