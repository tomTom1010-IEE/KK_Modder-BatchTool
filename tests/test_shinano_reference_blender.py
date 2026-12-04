"""Opt-in: generate the Shinano reference from your own Shinano 1.02 FBX (G2.1). Needs data the repository does not
contain, so it only runs when the FBX is given:

    KKVRC_SHINANO_FBX=<.../Shinano_ver1.02_AMSv0.0.12/FBX/Shinano.fbx>
    [KKVRC_RESEARCH_LIBRARY=<folder with the research library's shinano-*.json/.npz, for the tolerance checks>]
    blender --factory-startup -b --python-exit-code 1 --python tests/test_shinano_reference_blender.py

Checks: the body passes the version check; generation writes a complete, loadable pair into a temporary cache root
without changing the user's object; with the research library: body and rig heads within 1 um, prealigned body within
1 um (G2.1 V2 as amended in supplement 1); a modified body and a body without its armature are refused and nothing is
written (V4).
"""
import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import addon_utils
import bmesh
import bpy
import numpy as np

FBX = os.environ.get('KKVRC_SHINANO_FBX')
if not FBX:
    print('SHINANO_REFERENCE_SKIPPED: set KKVRC_SHINANO_FBX to your Shinano 1.02 FBX to run this test')
    sys.exit(0)
errors = []
module = addon_utils.enable('kk_vrc_cloth_tools', default_set=False, handle_error=lambda e: errors.append(str(e)))
assert module is not None and not errors, errors
from kk_vrc_cloth_tools import cage_prealign  # noqa: E402
from kk_vrc_cloth_tools.garment_pipeline_store import load_bundle  # noqa: E402
from kk_vrc_cloth_tools.garment_l0 import shinano_reference as sr  # noqa: E402

for obj in list(bpy.data.objects):
    bpy.data.objects.remove(obj, do_unlink=True)
bpy.ops.import_scene.fbx(filepath=FBX, use_anim=False)
body = bpy.data.objects['Body_base']
assert sr.differences(body) == [], sr.differences(body)
keys_before = [(k.name, k.value) for k in body.data.shape_keys.key_blocks]
root = Path(tempfile.mkdtemp(prefix='kkvrc-shinano-ref-'))
folder = sr.generate(body, root=root)
assert sr.cached(root) == folder and not any(p.name.endswith('.tmp') or '.tmp-' in p.name for p in root.iterdir())
assert [(k.name, k.value) for k in body.data.shape_keys.key_blocks] == keys_before
bundle = load_bundle(folder / sr.PAIR)
assert bundle['descriptor']['source_id'] == 'shinano' and bundle['descriptor']['target_id'] == 'kk-cc-torso-normal-feet'
assert len(bundle['source_body']['points']) == 13700

research = os.environ.get('KKVRC_RESEARCH_LIBRARY')
if research:
    research = Path(research)
    new, old = np.load(folder / 'shinano-body.npz'), np.load(research / 'shinano-body.npz')
    assert np.array_equal(new['triangles'], old['triangles']) and np.array_equal(new['regions'], old['regions'])
    assert np.linalg.norm(new['points'] - old['points'], axis=1).max() <= 1e-6
    heads_new = json.loads((folder / sr.RIG).read_text(encoding='utf-8'))['heads']
    heads_old = json.loads((research / sr.RIG).read_text(encoding='utf-8'))['heads']
    assert sorted(heads_new) == sorted(heads_old)
    assert max(np.linalg.norm(np.subtract(heads_new[k], heads_old[k])) for k in heads_old) <= 1e-6
    model_new = json.loads((folder / 'shinano-prealign.json').read_text(encoding='utf-8'))
    model_old = json.loads((research / 'shinano-prealign.json').read_text(encoding='utf-8'))
    shift = np.linalg.norm(cage_prealign.deform(old['points'], model_new) - cage_prealign.deform(old['points'], model_old),
                           axis=1).max()
    assert shift <= 1e-6, shift
    print('tolerances: body, rig heads and prealigned body within 1 um of the research library')

refused = root / 'refused'
broken = body.copy(); broken.data = body.data.copy(); bpy.context.scene.collection.objects.link(broken)
bm = bmesh.new(); bm.from_mesh(broken.data); bm.verts.ensure_lookup_table()
bmesh.ops.delete(bm, geom=[bm.verts[0]], context='VERTS'); bm.to_mesh(broken.data); bm.free()
loose = body.copy(); loose.data = body.data.copy(); bpy.context.scene.collection.objects.link(loose)
loose.modifiers.clear()
for obj in (broken, loose):
    try:
        sr.generate(obj, root=refused)
        raise AssertionError('a body that is not the validated Shinano body must be refused')
    except ValueError as exc:
        assert 'not the validated Shinano body' in str(exc), exc
assert not refused.exists()
print('SHINANO_REFERENCE_OK: version check, generation, cache, loadable pair, refusals')
