"""Export garment parts from the open Blender scene as L0 inputs (G2), ported from the research exporters.

Reference implementations: garment-zeroshot-20261130/scripts/export24.py (doc 28) and
garment-regression-20261130/scripts/export26_kk.py (doc 26). Same numerics, step by step:
  1. the garment rig is put in its rest pose: pose_position POSE, every pose bone's matrix_basis = identity;
  2. Toe_heels / Toe_highheels are 0 on every exported part (FLAT foot baseline; export26_kk does this for all parts);
  3. similarity registration of the garment rig onto the reference Shinano rig, from the heads of the canonical bones
     present in both rigs (shinano-rig.json of the Shinano reference generated from the user's own Shinano import,
     shinano_reference.py; G2.1): applied to the root objects of the garment hierarchy only when the bone gap > 1e-4 m
     and the residual <= 1e-3 m;
  4. per part: world coordinates matrix_world @ co of the evaluated mesh (mathutils, then float32), loop triangles,
     polygons, regions from cage_blender.capture, and the attachment semantics.
Differences from the research scripts: nothing is imported, opened or deleted. The scene's own objects are
exported, and every temporary change (pose, heel keys, registration transforms) is restored afterwards. Parts are
exported in the order given (the research jobs used the catalog order; the add-on sorts by name).
Other shape keys keep the values set in the scene; all of them are recorded. The record names the reference library
(bundle_path: the pair file next to the reference rig), which the job building reads.
"""
import json
import re
from pathlib import Path

import bpy
import numpy as np
from mathutils import Matrix

from .. import cage_blender
from . import attachment

HEEL_KEYS = ('Toe_heels', 'Toe_highheels')
REGISTRATION_GAP_M = 1e-4
REGISTRATION_RESIDUAL_M = 1e-3
UNSAFE_NAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def reference_rig(reference):
    """The reference Shinano rig heads of a Shinano reference folder (shinano_reference.py)."""
    path = Path(reference) / 'shinano-rig.json'
    if not path.is_file():
        raise ValueError('The Shinano reference has not been generated (no shinano-rig.json in ' + str(reference) + ')')
    return json.loads(path.read_text(encoding='utf-8'))


def write_json(path, value):
    """Research `write`: UTF-8, indent 2, trailing newline."""
    path = Path(path); path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def mesh(obj):
    """Evaluated world coordinates, loop triangles and polygons (export24.mesh without the UV list)."""
    dg = bpy.context.evaluated_depsgraph_get()
    ev = obj.evaluated_get(dg)
    m = ev.to_mesh(preserve_all_data_layers=True, depsgraph=dg)
    try:
        p = np.array([ev.matrix_world @ v.co for v in m.vertices])
        m.calc_loop_triangles()
        t = np.array([x.vertices[:] for x in m.loop_triangles], np.int32)
        f = [list(x.vertices) for x in m.polygons]
        return p, t, f
    finally:
        ev.to_mesh_clear()


def reset(rig):
    rig.data.pose_position = 'POSE'
    for b in (rig.pose.bones if rig.pose else []):
        b.matrix_basis = Matrix.Identity(4)


def zero_heels(obj):
    if obj.data.shape_keys:
        for n in HEEL_KEYS:
            if n in obj.data.shape_keys.key_blocks:
                obj.data.shape_keys.key_blocks[n].value = 0.


def similarity(a, b):
    """export24.similarity, verbatim: least-squares rotation, uniform scale and translation mapping a onto b."""
    ma, mb = a.mean(0), b.mean(0); x, y = a - ma, b - mb; u, s, vt = np.linalg.svd(y.T @ x / len(x))
    d = np.diag([1, 1, np.sign(np.linalg.det(u @ vt))]); rot = u @ d @ vt
    scale = float((s * np.diag(d)).sum() / (x * x).sum(1).mean()); shift = mb - scale * rot @ ma
    M = np.eye(4); M[:3, :3] = scale * rot; M[:3, 3] = shift
    return M, scale, float(np.linalg.norm((scale * (rot @ a.T)).T + shift - b, axis=1).max())


def root_of(obj):
    while obj.parent is not None:
        obj = obj.parent
    return obj


class SceneState:
    """Everything the export changes temporarily, recorded exactly and restored afterwards."""

    def __init__(self, rig, objects, roots):
        self.rig = rig
        self.pose_position = rig.data.pose_position
        self.basis = [(b, b.matrix_basis.copy()) for b in (rig.pose.bones if rig.pose else [])]
        self.keys = [(k, k.value) for o in objects if o.data.shape_keys
                     for k in o.data.shape_keys.key_blocks if k.name in HEEL_KEYS]
        self.transforms = [(o, o.location.copy(), o.rotation_mode, o.rotation_euler.copy(),
                            o.rotation_quaternion.copy(), tuple(o.rotation_axis_angle), o.scale.copy()) for o in roots]

    def restore(self):
        for o, location, mode, euler, quaternion, axis_angle, scale in self.transforms:
            o.rotation_mode = mode
            o.location = location; o.rotation_euler = euler; o.rotation_quaternion = quaternion
            o.rotation_axis_angle = axis_angle; o.scale = scale
        for key, value in self.keys:
            key.value = value
        for bone, basis in self.basis:
            bone.matrix_basis = basis
        self.rig.data.pose_position = self.pose_position


def check_inputs(rig, parts, auxiliary):
    if bpy.context.mode != 'OBJECT':
        raise ValueError('Switch to Object Mode before exporting the garment')
    if rig is None or rig.type != 'ARMATURE':
        raise ValueError('Choose the garment armature (the Shinano rig the garment was imported with)')
    if not parts:
        raise ValueError('Choose at least one garment part to fit')
    seen = set()
    for obj in [*parts, *auxiliary]:
        if obj is None or obj.type != 'MESH':
            raise ValueError('Every garment part must be a mesh object')
        if obj.name in seen:
            raise ValueError(f'Part {obj.name!r} is listed twice')
        seen.add(obj.name)
        if UNSAFE_NAME.search(obj.name) or obj.name != obj.name.strip() or obj.name.endswith('.'):
            raise ValueError(f'Rename part {obj.name!r}: names become file names and may not contain <>:"/\\|?* '
                             'or end with a space or dot')


def export(rig, parts, auxiliary, folder, *, case_id, reference):
    """Write folder/parts/<part>.npz|.faces.json|.asset.json and folder/export.json. Returns the record.

    parts are cleaned by L0; auxiliary parts (shoes, head accessories, wings, ...) are only prealigned.
    reference: the Shinano reference folder (shinano-rig.json and shinano-kk.pair.json).
    """
    parts, auxiliary = list(parts), list(auxiliary)
    check_inputs(rig, parts, auxiliary)
    folder = Path(folder)
    bundle_path = str((Path(reference) / 'shinano-kk.pair.json').resolve())
    reference = reference_rig(reference)
    out = folder / 'parts'
    out.mkdir(parents=True, exist_ok=True)
    objects = [*parts, *auxiliary]
    roots = list(dict.fromkeys(root_of(o) for o in [rig, *objects]))
    state = SceneState(rig, objects, roots)
    try:
        reset(rig)
        for obj in objects:
            zero_heels(obj)
        bpy.context.view_layer.update()
        names = sorted(n for n in reference['heads'] if n in rig.data.bones)
        if len(names) < 3:
            raise ValueError(f'The garment armature has only {len(names)} canonical Shinano bones; '
                             'it does not look like a Shinano rig')
        a = np.array([rig.matrix_world @ rig.data.bones[n].head_local for n in names])
        b = np.array([reference['heads'][n] for n in names])
        gap = float(np.linalg.norm(a - b, axis=1).max())
        M, scale, res = similarity(a, b)
        applied = gap > REGISTRATION_GAP_M and res <= REGISTRATION_RESIDUAL_M
        if applied:
            T = Matrix(M.tolist())
            for o in roots:
                o.matrix_world = T @ o.matrix_world
            bpy.context.view_layer.update()
        after = a @ M[:3, :3].T + M[:3, 3]
        bones = [dict(bone=n, original_difference_m=float(np.linalg.norm(p - q)),
                      post_similarity_residual_m=float(np.linalg.norm(t - q)))
                 for n, p, q, t in zip(names, a, b, after)]
        record = dict(
            schema='kkvrc.garment-export/1', case_id=case_id, rig=rig.name, blender=bpy.app.version_string,
            similarity=dict(matrix=M.tolist(), scale=scale, residual_m=res, applied=applied,
                            pre_registration_bone_gap_m=gap, canonical_bones=len(names),
                            largest_five_original=sorted(bones, key=lambda r: r['original_difference_m'], reverse=True)[:5],
                            largest_five_residual=sorted(bones, key=lambda r: r['post_similarity_residual_m'], reverse=True)[:5],
                            handling=('registered similarity' if applied else
                                      'no transform; mesh gate required' if res > REGISTRATION_RESIDUAL_M else
                                      'no transform; original bone gap within 1e-4m'),
                            mesh_gate_required=res > REGISTRATION_RESIDUAL_M),
            part_order=[o.name for o in parts], auxiliary_order=[o.name for o in auxiliary],
            parts={}, auxiliary={}, heel_keys_zeroed=list(HEEL_KEYS), static_pose='identity; flat source body',
            shape_keys={}, bound_to_rig={}, bundle_path=bundle_path)
        for obj in objects:
            bpy.context.view_layer.update()
            raw = cage_blender.capture(obj)
            p, t, f = mesh(obj)
            if len(p) != len(obj.data.vertices):
                raise ValueError(f'{obj.name}: modifiers change the vertex count ({len(obj.data.vertices)} -> {len(p)}); '
                                 'only deforming modifiers are supported')
            path = out / (obj.name + '.npz')
            np.savez_compressed(path, points=np.asarray(p, np.float32), triangles=t, regions=np.asarray(raw['regions']))
            write_json(path.with_suffix('.faces.json'), f)
            sem = attachment.attachment_semantics(obj)
            write_json(path.with_suffix('.asset.json'), dict(attachment_semantics=sem, source_object=obj.name,
                                                             foot_baseline='FLAT'))
            group = 'parts' if obj in parts else 'auxiliary'
            record[group][obj.name] = dict(vertices=len(p), polygons=len(f), triangles=len(t),
                                           attachment_semantics=sem, unknown_regions=raw['metadata']['unclassified_vertices'])
            record['shape_keys'][obj.name] = ({k.name: float(k.value) for k in obj.data.shape_keys.key_blocks}
                                              if obj.data.shape_keys else {})
            record['bound_to_rig'][obj.name] = cage_blender.rig_of(obj) == rig
        write_json(folder / 'export.json', record)
        return record
    finally:
        state.restore()
        bpy.context.view_layer.update()
