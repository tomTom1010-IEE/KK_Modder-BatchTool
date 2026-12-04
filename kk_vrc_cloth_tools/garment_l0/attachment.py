"""Attachment semantics of a garment part (moved verbatim from the frozen research module).

Source: garment-body-field-20261012/implementation/kk_vrc_cloth_tools/garment_pipeline_blender.py,
function attachment_semantics (the research exporters export24.py / export26_kk.py write it to <part>.asset.json
and into the job items). The L0 runner does not read it; it is kept so that G2 jobs carry the same fields as the
research jobs. Only the import lines differ from the original module.
"""
from .. import bone_names, cage_blender, vrc_bone_rules


def attachment_semantics(obj):
    """Inspect ancestry to expose unsupported head/held-prop inputs, not to fit."""
    rig = cage_blender.rig_of(obj)
    def owner(name):
        visited = set()
        while name and name not in visited:
            visited.add(name)
            semantic = bone_names.lookup(vrc_bone_rules.VRC_BODY_SEMANTICS, name)
            if semantic: return semantic
            b = rig.data.bones.get(name) if rig else None
            name = b.parent.name if b and b.parent else None
        return 'UNKNOWN'
    mapping = {g.index: owner(g.name) for g in obj.vertex_groups}
    totals = {}
    for v in obj.data.vertices:
        for g in v.groups:
            k = mapping[g.group]; totals[k] = totals.get(k, 0.) + g.weight
    s = sum(totals.values())
    return {k: float(v / max(s, 1e-20)) for k, v in totals.items() if v > 0}
