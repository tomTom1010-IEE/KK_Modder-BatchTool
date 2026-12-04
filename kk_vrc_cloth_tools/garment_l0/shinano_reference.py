"""Shinano side of the L0 reference library, generated in Blender from the user's own Shinano import (G2.1).

The add-on ships no Shinano data (user decision 03-04/12/2026). The KK side ships in library/kk; the Shinano side is
built here once from the user's Shinano 1.02 body and rig and cached in the user data folder:

  shinano-body.npz                 source body: Body_base copy with Corset = 1, every other key 0, heel keys 0
  shinano-medium.json              Shinano cage (only checked when the library loads; L0's output does not use it)
  shinano-prealign.json            prealignment model: cage_prealign.build(landmarks, bodies)
  shinano-medium-prealigned.json   the cage after prealignment
  shinano-rig.json                 rest heads of the canonical Shinano bones (registration of garment rigs)
  shinano-kk.pair.json             the pair descriptor (with copies of kk-medium.json and target-body.npz)

The steps and their order are those of the research scripts that built the shipped library (provenance:
garment-workflow/analysis/g-library-provenance-20261203.md): cage-ablation-flat-20261002/prepare_inputs.py (body
snapshot, source cage), cage-ablation-prealign-density-20261003/prepare.py (medium relabelling, prealignment,
prealigned cage), garment-solidify-g2-20261201/tools/make_rig_library.py (rig heads) and
garment-unified-lune-validation-20261003/prepare_inputs.py (pair). Run on the research scene they reproduce the
research files byte for byte (G2.1 V1); from a fresh import they differ only by the import's float noise (V2).

Only the validated Shinano version is accepted (decision D2): counts and hashes of topology and names, no geometry.
"""
import copy
import hashlib
import json
import shutil
import uuid
from pathlib import Path

import bpy
import numpy as np

from .. import cage_baseline, cage_blender, cage_prealign, cage_profiles
from ..garment_pipeline_store import write_bundle
from . import environment

LIBRARY = Path(__file__).with_name('library') / 'kk'
PAIR = 'shinano-kk.pair.json'
RIG = 'shinano-rig.json'
SOURCE_ID, TARGET_ID = 'shinano', 'kk-cc-torso-normal-feet'
HEEL_KEYS = {'Toe_heels': 0., 'Toe_highheels': 0.}       # flat-foot baseline (research FLAT input)
STATE_KEYS = {'Corset': 1.}                              # the avatar state of the research body; all others 0

# The validated Shinano 1.02 body (Shinano_ver1.02_AMSv0.0.12, Body_base). Counts and SHA-256 of the topology and of
# the names only: these identify the asset without containing its geometry. The reference (basis) key is left out of
# the key names, because its name depends on Blender's interface language.
VERSION = {
    'label': 'Shinano 1.02 (Body_base)',
    'vertices': 13700, 'polygons': 14621, 'vertex_groups': 61, 'shape_keys': 47, 'bones': 275,
    'topology_sha256': '2e455dc949edff758a7a5eee22c82be4cf7096ab2fd63ea6ed0f318a5e38c1f8',
    'group_names_sha256': '069d53f5b27b816c7ef802485d1a7e1725e809b694241310a345f8b3cfa5593c',
    'key_names_sha256': '3910adfdae4c7cccb67d23a70d8f99340dd867da37d9159ce9dcd57b96b8e32b',
}

# Canonical Shinano bone names (names only), as in garment-zeroshot-20261130/scripts/common_names.py.
_FINGERS = ('thumb', 'index', 'middle', 'ring', 'little')
_JOINTS = ('Proximal', 'Intermediate', 'Distal')
_CANON_LEFT = ['Hips', 'Spine', 'Chest', 'Neck', 'Head', 'Shoulder.L', 'Upper_arm.L', 'Upper_arm_support.L',
               'Lower_arm.L', 'Lower_arm_support.L', 'Hand.L', 'Upper_leg.L', 'Lower_leg.L', 'Foot.L', 'Toe.L',
               'Breast_root.L', 'Breast_1.L', 'Breast_2.L', 'Butt.L']
_CANON_LEFT += [f'{f.capitalize()} {j}.L' for f in _FINGERS for j in _JOINTS]


def canonical_bones():
    names = []
    for name in _CANON_LEFT:
        names.append(name)
        if name.endswith('.L'):
            names.append(name[:-2] + '.R')
    return names


def reference_root():
    """Cache of generated references in the user data folder (decision D4); survives add-on updates."""
    return environment.runtime_root() / 'reference'


def folder_name():
    return 'shinano-' + (VERSION['topology_sha256'] or 'unknown')[:12]


def cached(root=None):
    """The generated reference folder, or None when it has not been generated (or is incomplete)."""
    folder = Path(root or reference_root()) / folder_name()
    return folder if (folder / PAIR).is_file() and (folder / RIG).is_file() else None


def rig_of(body):
    return next((m.object for m in body.modifiers if m.type == 'ARMATURE' and m.object), None)


def fingerprint(body):
    """Counts and hashes of topology and names of a Shinano body (no geometry)."""
    mesh = body.data
    loop_total = np.empty(len(mesh.polygons), np.int64); mesh.polygons.foreach_get('loop_total', loop_total)
    verts = np.empty(len(mesh.loops), np.int64); mesh.loops.foreach_get('vertex_index', verts)
    rows = np.split(verts, np.cumsum(loop_total)[:-1]) if len(loop_total) else []
    topology = np.concatenate([np.r_[len(r), r] for r in rows]).astype('<i8') if rows else np.zeros(0, '<i8')
    keys = mesh.shape_keys
    names = [k.name for k in keys.key_blocks if k != keys.reference_key] if keys else []
    rig = rig_of(body)
    return {'vertices': len(mesh.vertices), 'polygons': len(mesh.polygons), 'vertex_groups': len(body.vertex_groups),
            'shape_keys': len(names), 'bones': len(rig.data.bones) if rig else 0,
            'topology_sha256': hashlib.sha256(topology.tobytes()).hexdigest(),
            'group_names_sha256': hashlib.sha256('\n'.join(g.name for g in body.vertex_groups).encode()).hexdigest(),
            'key_names_sha256': hashlib.sha256('\n'.join(names).encode()).hexdigest()}


def differences(body):
    """What differs from the validated Shinano version; empty when the body is accepted."""
    if body is None or body.type != 'MESH':
        return ['choose the Shinano body mesh (Body_base of your Shinano import)']
    if rig_of(body) is None:
        return ['the body has no Armature modifier with its Shinano armature']
    found = fingerprint(body)
    labels = {'vertices': 'vertices', 'polygons': 'faces', 'vertex_groups': 'vertex groups', 'shape_keys': 'shape keys',
              'bones': 'armature bones', 'topology_sha256': 'mesh topology', 'group_names_sha256': 'vertex group names',
              'key_names_sha256': 'shape key names'}
    out = []
    for key, label in labels.items():
        if found[key] != VERSION[key]:
            out.append(f'{label} differ' if key.endswith('sha256') else f'{label}: {found[key]} (expected {VERSION[key]})')
    return out


def _flat_copy(body, collection):
    """cage-ablation-flat-20261002/prepare_inputs.py: shape_copy with the heel keys at 0, on top of the avatar state
    (Corset = 1, every other key 0). The user's object is not changed: the state is set on the copy."""
    flat = cage_baseline.shape_copy(body, HEEL_KEYS, collection=collection, suffix='.FlatReference')
    keys = flat.data.shape_keys
    for key in keys.key_blocks:
        if key != keys.reference_key and key.name not in HEEL_KEYS:
            key.value = STATE_KEYS.get(key.name, 0.)
    bpy.context.view_layer.update()
    return flat


def _build(body, folder):
    """Write the Shinano files and the pair into folder (research order and formats)."""
    folder = Path(folder)
    collection = bpy.data.collections.new('KKVRC Shinano Reference (temporary)')
    bpy.context.scene.collection.children.link(collection)
    flat = None
    try:
        flat = _flat_copy(body, collection)
        # FLAT prepare_inputs.py: body snapshot and source cage.
        snapshot = cage_blender.capture(flat)
        np.savez_compressed(folder / 'shinano-body.npz', points=snapshot['points'],
                            triangles=cage_blender._triangles(snapshot['faces']),
                            regions=np.asarray(snapshot['regions']))
        base = cage_profiles.load(LIBRARY / 'kk-flat-baseline.json')
        profile = cage_blender.make_source_profile(base, flat, profile_id='shinano-flat')
        profile['metadata']['foot_baseline'] = 'FLAT'
        profile['metadata']['heel_keys_zeroed'] = list(HEEL_KEYS)
        cage_profiles.save(profile, folder / 'shinano-flat.json')
        # prealign-density prepare.py: medium density (identity lineage over the KK baseline), relabelled.
        points = np.asarray(base['points'])
        faces = cage_blender._triangles(base['faces']).tolist()
        ids = np.repeat(np.arange(len(points))[:, None], 3, axis=1)
        weights = np.tile([1., 0., 0.], (len(points), 1))
        labels = np.array(base['regions'])[ids[np.arange(len(ids)), weights.argmax(axis=1)]]
        original = cage_profiles.load(folder / 'shinano-flat.json')
        coords = np.einsum('vk,vki->vi', weights, np.asarray(original['points'])[ids])
        meta = copy.deepcopy(original['metadata'])
        meta.update({'density_resampled_from': original['profile_id'], 'foot_baseline': 'FLAT'})
        medium = cage_profiles.make('shinano-medium', 'flat-density-v1-medium', coords, faces, labels.tolist(),
                                    metadata=meta, unit_scale=base['unit_scale'])
        cage_profiles.save(medium, folder / 'shinano-medium.json')
        # Prealignment model and the prealigned cage.
        target_data = np.load(LIBRARY / 'target-body.npz')
        target_body = {k: target_data[k] for k in ('points', 'regions')}
        source = cage_profiles.load(folder / 'shinano-medium.json')
        source_data = np.load(folder / 'shinano-body.npz')
        source_body = {k: source_data[k] for k in ('points', 'regions')}
        model = cage_prealign.build(source['metadata']['landmarks'], base['metadata']['landmarks'],
                                    source_body, target_body)
        (folder / 'shinano-prealign.json').write_text(json.dumps(model, indent=2), encoding='utf-8')
        prealigned = cage_profiles.load(folder / 'shinano-medium.json')
        prealigned['points'] = cage_prealign.deform(np.asarray(prealigned['points']), model).tolist()
        prealigned['profile_id'] += '-prealigned'
        prealigned['metadata']['prealignment_model'] = 'shinano-prealign.json'
        cage_profiles.save(prealigned, folder / 'shinano-medium-prealigned.json')
        (folder / 'shinano-flat.json').unlink()
        # make_rig_library.py: rest heads of the canonical bones (the pose does not enter).
        rig = rig_of(body)
        names = sorted(n for n in canonical_bones() if n in rig.data.bones)
        heads = {n: [float(c) for c in (rig.matrix_world @ rig.data.bones[n].head_local)] for n in names}
        record = {'schema': 'kkvrc.garment-reference-rig/1', 'avatar': 'shinano', 'object': rig.name,
                  'rule': ('canonical Shinano bones present in both rigs, sorted by name; head = matrix_world @ '
                           'head_local; the similarity is applied to the garment hierarchy only when the '
                           'pre-registration bone gap > 1e-4 m and the residual <= 1e-3 m'),
                  'source': {'generated_by': 'kk_vrc_cloth_tools.garment_l0.shinano_reference',
                             'blender': bpy.app.version_string, 'version': VERSION['label']},
                  'canonical_bones': len(names), 'heads': heads}
        (folder / RIG).write_text(json.dumps(record, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
        # The pair (lune-validation prepare_inputs.py), self-contained: the KK files are copied next to it.
        for name in ('kk-medium.json', 'target-body.npz'):
            shutil.copy2(LIBRARY / name, folder / name)
        files = {'source_cage': folder / 'shinano-medium.json', 'prealigned_cage': folder / 'shinano-medium-prealigned.json',
                 'target_cage': folder / 'kk-medium.json', 'reference_cage': folder / 'shinano-medium-prealigned.json',
                 'prealign': folder / 'shinano-prealign.json', 'source_body': folder / 'shinano-body.npz',
                 'target_body': folder / 'target-body.npz'}
        state = {'source_body': snapshot['metadata'], 'explicit_heel_overrides': HEEL_KEYS,
                 'avatar_state_keys': STATE_KEYS, 'version': fingerprint(body),
                 'generated_by': 'kk_vrc_cloth_tools.garment_l0.shinano_reference',
                 'blender': bpy.app.version_string}
        write_bundle(folder / PAIR, files, source_id=SOURCE_ID, target_id=TARGET_ID, state=state)
    finally:
        if flat is not None:
            data = flat.data
            bpy.data.objects.remove(flat, do_unlink=True)
            if data.users == 0:
                bpy.data.meshes.remove(data)
        bpy.data.collections.remove(collection)
        bpy.context.view_layer.update()


def generate(body, root=None, *, check=True):
    """Generate (or regenerate) the Shinano reference from the user's Shinano body. Returns the folder.

    The validated version only (refused otherwise, nothing written). The files are written into a temporary folder
    that replaces the cached one when complete, so an interrupted run never leaves a half-written reference."""
    if check:
        problems = differences(body)
        if problems:
            raise ValueError('This is not the validated Shinano body (' + VERSION['label'] + '): '
                             + '; '.join(problems) + '. Nothing was generated.')
    if bpy.context.scene.unit_settings.scale_length != 1.0:
        raise ValueError('Set the scene unit scale to 1.0 before generating the Shinano reference')
    root = Path(root or reference_root())
    root.mkdir(parents=True, exist_ok=True)
    final = root / folder_name()
    temporary = root / f'{final.name}.tmp-{uuid.uuid4().hex[:8]}'
    temporary.mkdir()
    try:
        _build(body, temporary)
        if final.exists():
            shutil.rmtree(final)
        temporary.rename(final)
    finally:
        if temporary.exists():
            shutil.rmtree(temporary, ignore_errors=True)
    return final
