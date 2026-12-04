"""Run with factory-startup Blender: G2 garment fitting in the add-on, without the locked environment.

Synthetic scene: a Shinano-like rig built from the library's reference bone heads, one garment part bound to it,
one auxiliary part, a KK body made from the library's KK body reference and a KK rig.
Checks: export files and record, exact restoration of the scene (pose, heel keys, transforms), the similarity
registration (applied for an offset rig, giving the same coordinates), the KK body check (pass and refusal),
write-back (coordinates, topology, vertex groups, modifiers, originals untouched), the default part roles, and
running fits (Cancel, a new run in the same scene, opening another file, disabling the add-on; stand-in processes).
"""
import json
import math
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import addon_utils
import bpy
import numpy as np
from mathutils import Matrix, Vector

errors = []
module = addon_utils.enable('kk_vrc_cloth_tools', default_set=True, handle_error=lambda exc: errors.append(str(exc)))
assert module is not None and not errors, errors
from kk_vrc_cloth_tools.garment_l0 import blender_export, blender_writeback, ui  # noqa: E402

# The panel has its own sidebar tab, open by default; the weight tools keep 'KK/VRC Tools'.
assert ui.KKVRC_PT_garment_fit.bl_category == 'garment fit'
assert 'DEFAULT_CLOSED' not in getattr(ui.KKVRC_PT_garment_fit, 'bl_options', set())
assert not any(getattr(cls, 'bl_category', None) == 'garment fit' for cls in bpy.types.Panel.__subclasses__()
               if cls is not ui.KKVRC_PT_garment_fit)

LIB = Path(blender_export.__file__).with_name('library') / 'kk'
# A made-up humanoid with Shinano bone names: the add-on ships no Shinano data (G2.1), so neither does the test.
heads = {'Hips': (0, 0, .90), 'Spine': (0, 0, 1.0), 'Chest': (0, 0, 1.12), 'Neck': (0, 0, 1.32), 'Head': (0, 0, 1.42)}
for _side, _s in (('L', 1), ('R', -1)):
    heads.update({f'Shoulder.{_side}': (_s * .04, 0, 1.30), f'Upper_arm.{_side}': (_s * .14, 0, 1.30),
                  f'Lower_arm.{_side}': (_s * .38, 0, 1.30), f'Hand.{_side}': (_s * .60, 0, 1.30),
                  f'Upper_leg.{_side}': (_s * .09, 0, .88), f'Lower_leg.{_side}': (_s * .09, 0, .48),
                  f'Foot.{_side}': (_s * .09, 0, .08), f'Toe.{_side}': (_s * .09, -.10, .02)})
heads = {name: [float(c) for c in head] for name, head in heads.items()}


def make_rig(name):
    data = bpy.data.armatures.new(name)
    rig = bpy.data.objects.new(name, data)
    bpy.context.scene.collection.objects.link(rig)
    bpy.context.view_layer.objects.active = rig
    bpy.ops.object.mode_set(mode='EDIT')
    for bone, head in heads.items():
        b = data.edit_bones.new(bone)
        b.head = Vector(head)
        b.tail = Vector(head) + Vector((0, 0, 0.05))
    bpy.ops.object.mode_set(mode='OBJECT')
    return rig


def make_part(name, rig, center, groups=('Hips', 'Spine'), size=0.12):
    bpy.ops.mesh.primitive_uv_sphere_add(segments=12, ring_count=8, radius=size, location=center)
    obj = bpy.context.active_object
    obj.name = name
    obj.data.name = name + '-mesh'
    for g in groups:
        vg = obj.vertex_groups.new(name=g)
        vg.add(list(range(len(obj.data.vertices))), 0.5, 'REPLACE')
    obj.modifiers.new('Armature', 'ARMATURE').object = rig
    obj.shape_key_add(name='Basis')
    heel = obj.shape_key_add(name='Toe_heels')
    for v in heel.data:
        v.co.z += 0.01
    heel.value = 0.7
    other = obj.shape_key_add(name='Puff')
    for v in other.data:
        v.co *= 1.02
    other.value = 0.5
    return obj


rig = make_rig('Armature.garment')
hips = Vector(heads['Hips'])
part = make_part('Skirt', rig, hips + Vector((0, 0, -0.1)))
shoe = make_part('Shoes', rig, Vector(heads['Foot.L']), groups=('Foot.L',), size=0.05)
rig.pose.bones['Spine'].rotation_mode = 'XYZ'
rig.pose.bones['Spine'].rotation_euler = (0.3, 0, 0)
bpy.context.view_layer.update()
pose_before = {b.name: b.matrix_basis.copy() for b in rig.pose.bones}
evaluated_posed = blender_writeback.evaluated_points(part)

tmp = Path(tempfile.mkdtemp(prefix='kkvrc-g2-'))
reference = tmp / 'reference'           # a stand-in for the generated Shinano reference: only the rig heads are read
reference.mkdir()
(reference / 'shinano-rig.json').write_text(json.dumps({'heads': heads}), encoding='utf-8')
record = blender_export.export(rig, [part], [shoe], tmp / 'a' / 'export', case_id='synthetic-a', reference=reference)
assert record['bundle_path'] == str((reference / 'shinano-kk.pair.json').resolve())
# files and record
d = np.load(tmp / 'a/export/parts/Skirt.npz', allow_pickle=False)
assert d['points'].dtype == np.float32 and d['triangles'].dtype == np.int32 and d['points'].shape == (len(part.data.vertices), 3)
assert len(d['regions']) == len(part.data.vertices)
faces = json.loads((tmp / 'a/export/parts/Skirt.faces.json').read_text(encoding='utf-8'))
assert len(faces) == len(part.data.polygons)
assert record['part_order'] == ['Skirt'] and record['auxiliary_order'] == ['Shoes']
assert record['similarity']['applied'] is False and record['similarity']['pre_registration_bone_gap_m'] < 1e-6, record['similarity']
assert record['shape_keys']['Skirt']['Toe_heels'] == 0.0 and abs(record['shape_keys']['Skirt']['Puff'] - 0.5) < 1e-7
# the exported part is in the rest pose with the heel key at 0 and Puff at 0.5
rest = d['points'].astype(float)
# restoration: pose, heel key, transforms
assert all(rig.pose.bones[n].matrix_basis == m for n, m in pose_before.items())
assert abs(part.data.shape_keys.key_blocks['Toe_heels'].value - 0.7) < 1e-7
assert np.array_equal(blender_writeback.evaluated_points(part), evaluated_posed)

# similarity registration: offset the whole garment hierarchy, export again, same coordinates
T = Matrix.Translation((0.03, -0.02, 0.05)) @ Matrix.Rotation(math.radians(2), 4, 'Z') @ Matrix.Scale(1.01, 4)
rig.matrix_world = T @ rig.matrix_world
for obj in (part, shoe):
    obj.matrix_world = T @ obj.matrix_world
bpy.context.view_layer.update()
location_before = [tuple(o.location) for o in (rig, part, shoe)]
record_b = blender_export.export(rig, [part], [shoe], tmp / 'b' / 'export', case_id='synthetic-b', reference=reference)
assert record_b['similarity']['applied'] is True, record_b['similarity']
assert record_b['similarity']['residual_m'] < 1e-5
moved = np.load(tmp / 'b/export/parts/Skirt.npz', allow_pickle=False)['points'].astype(float)
assert np.abs(moved - rest).max() < 2e-5, np.abs(moved - rest).max()
assert [tuple(o.location) for o in (rig, part, shoe)] == location_before
for obj in (rig, part, shoe):
    obj.matrix_world = T.inverted() @ obj.matrix_world
bpy.context.view_layer.update()

# KK body check: refusal for a wrong body, pass for the reference geometry
with np.load(LIB / 'kk-body-reference.npz', allow_pickle=False) as refs:
    ref = refs['o_body_a_0'].astype(float)
wrong = bpy.data.meshes.new('wrong-body')
wrong.from_pydata([tuple(p) for p in ref[:100]], [], [])
wrong_obj = bpy.data.objects.new('WrongBody', wrong)
bpy.context.scene.collection.objects.link(wrong_obj)
refusal = blender_writeback.check_kk_body(wrong_obj)
assert not refusal['passed'] and 'not the reference KK body' in refusal['message'], refusal
body_mesh = bpy.data.meshes.new('kk-body')
body_mesh.from_pydata([tuple(p) for p in ref], [], [])
body = bpy.data.objects.new('o_body_a', body_mesh)
bpy.context.scene.collection.objects.link(body)
kk_rig = bpy.data.objects.new('Armature.KK', bpy.data.armatures.new('Armature.KK'))
bpy.context.scene.collection.objects.link(kk_rig)
body.modifiers.new('Armature', 'ARMATURE').object = kk_rig
accepted = blender_writeback.check_kk_body(body)
assert accepted['passed'] and accepted['matched_reference'] == 'o_body_a_0', accepted

# write-back from a fabricated run: L0 = exported + 1 cm in x
run = tmp / 'a'
job = {'case_id': 'synthetic-a', 'items': [{'id': 'Skirt'}], 'auxiliary': [{'id': 'Shoes'}]}
(run / 'job.json').write_text(json.dumps(job), encoding='utf-8')
(run / 'result/states').mkdir(parents=True)
(run / 'result/reports').mkdir(parents=True)
fitted = (rest + [0.01, 0, 0]).astype(np.float32)
np.savez_compressed(run / 'result/states/L0.npz', points=fitted, offsets=np.array([0, len(fitted)], np.int32),
                    part_labels=np.repeat('Skirt', len(fitted)), raw_regions=d['regions'])
shoe_points = np.load(tmp / 'a/export/parts/Shoes.npz', allow_pickle=False)['points']
np.savez_compressed(run / 'result/states/L0-aux.npz', Shoes=shoe_points)
(run / 'result/reports/run.json').write_text(json.dumps({'preset': 'L0+C', 'base': 'F1a'}), encoding='utf-8')
vertices_before = np.array([v.co[:] for v in part.data.vertices])
created, report = blender_writeback.write_back(run, {'Skirt': part, 'Shoes': shoe}, kk_rig, body)
copy = created['Skirt']
back = np.array([v.co[:] for v in copy.data.vertices], dtype=np.float32)
assert np.array_equal(back, fitted) and copy.matrix_world == Matrix.Identity(4)
assert copy.data.shape_keys is None and [m.type for m in copy.modifiers] == ['ARMATURE'] and copy.modifiers[0].object == kk_rig
assert [g.name for g in copy.vertex_groups] == [g.name for g in part.vertex_groups]
assert [list(p.vertices) for p in copy.data.polygons] == [list(p.vertices) for p in part.data.polygons]
assert np.array_equal(np.array([v.co[:] for v in part.data.vertices]), vertices_before)
assert part.data.shape_keys is not None and len(part.modifiers) == 1
assert created['Shoes'].name == 'Shoes.L0' and report['collection'] == 'synthetic-a.L0'
info = json.loads(copy['kkvrc_garment_fit'])
assert info['role'] == 'cleaned' and json.loads(created['Shoes']['kkvrc_garment_fit'])['role'] == 'prealigned only'

# custom normals are carried vertex by vertex (G2, user report 02/12/2026: a rotation per polygon split almost every
# edge and showed as grid-like shading). Corners that shared a normal still share it, intended splits keep their
# angle, no edge becomes sharp; split copies of a point turn together; a double-sided shell keeps its own side.
def corner_normals(mesh):
    n = np.empty(len(mesh.loops) * 3, np.float32); mesh.corner_normals.foreach_get('vector', n)
    v = np.empty(len(mesh.loops), np.int64); mesh.loops.foreach_get('vertex_index', v)
    return n.reshape(-1, 3).astype(float), v


def corner_spread(mesh):
    n, v = corner_normals(mesh)
    out = np.zeros(len(mesh.vertices))
    for i in range(len(mesh.vertices)):
        c = n[v == i]
        if len(c) > 1:
            out[i] = np.degrees(np.arccos(np.clip((c @ c.T).min(), -1, 1)))
    return out


def sharp_count(mesh):
    a = mesh.attributes.get('sharp_edge')
    flags = np.zeros(len(mesh.edges), bool)
    if a is not None:
        a.data.foreach_get('value', flags)
    return int(flags.sum())


import bmesh  # noqa: E402
normals_collection = bpy.data.collections['synthetic-a.L0']
sphere = bpy.data.meshes.new('Sleeve')
bm = bmesh.new(); bmesh.ops.create_uvsphere(bm, u_segments=32, v_segments=16, radius=0.1); bm.to_mesh(sphere); bm.free()
sleeve = bpy.data.objects.new('Sleeve', sphere)
bpy.context.scene.collection.objects.link(sleeve)
sleeve.matrix_world = Matrix.Translation((0.2, 0.1, 1.0)) @ Matrix.Rotation(math.radians(90), 4, 'X')
sphere.shade_smooth()
local = np.array([v.co[:] for v in sphere.vertices])
equator = np.abs(local[:, 2]) < 1e-6
on_ring = equator[np.array([e.vertices[:] for e in sphere.edges])].all(1)
if 'sharp_edge' not in sphere.attributes:
    sphere.attributes.new('sharp_edge', 'BOOLEAN', 'EDGE')
sphere.attributes['sharp_edge'].data.foreach_set('value', on_ring)
radial = []
for poly in sphere.polygons:                 # radial normals, tilted 20 degrees apart across the sharp equator
    above = np.mean(local[list(poly.vertices), 2]) > 0
    for i in poly.vertices:
        n = local[i] / np.linalg.norm(local[i]) + (np.array([0, 0, 1.0]) * math.tan(math.radians(20)) * (1 if above else -1)
                                                   if equator[i] else 0)
        radial.append(tuple(n / np.linalg.norm(n)))
sphere.normals_split_custom_set(radial)
m = np.asarray(sleeve.matrix_world)
q = local @ m[:3, :3].T + m[:3, 3] - [0.2, 0.1, 1.0]
bent = (np.stack([1.4 * q[:, 0], 0.8 * q[:, 1] + 3.0 * q[:, 0] ** 2, q[:, 2] + 2.0 * q[:, 0] * q[:, 1]], 1)
        + [0.2, 0.1, 1.0]).astype(np.float32)
before = corner_spread(sphere)
sleeve_copy = blender_writeback.fitted_copy(sleeve, bent, kk_rig, normals_collection, {})
after = corner_spread(sleeve_copy.data)
assert after[~equator].max() < 0.5, after[~equator].max()                   # smooth stays smooth (per polygon: 17)
assert np.abs(after[equator] - before[equator]).max() < 0.5 and before[equator].min() > 39   # the crease keeps 40
assert sharp_count(sleeve_copy.data) == sharp_count(sphere) == int(on_ring.sum())

cape_mesh = bpy.data.meshes.new('Cape')
bm = bmesh.new()
for dx in (-0.05, 0.05):                     # two front panels meeting at a seam of duplicated vertices
    panel = bmesh.ops.create_grid(bm, x_segments=6, y_segments=10, size=0.05)
    bmesh.ops.translate(bm, verts=panel['verts'], vec=(dx, 0, 0))
lining = bmesh.ops.create_grid(bm, x_segments=12, y_segments=10, size=0.1)      # back shell on the same points
bmesh.ops.reverse_faces(bm, faces=list({f for v in lining['verts'] for f in v.link_faces}))
bm.to_mesh(cape_mesh); bm.free()
cape = bpy.data.objects.new('Cape', cape_mesh)
bpy.context.scene.collection.objects.link(cape)
cape_mesh.shade_smooth()
points = np.array([v.co[:] for v in cape_mesh.vertices])
is_back = np.arange(len(points)) >= len(points) - len(lining['verts'])
cape_mesh.normals_split_custom_set([(0, 0, -1.0) if is_back[i] else (0, 0, 1.0)
                                    for poly in cape_mesh.polygons for i in poly.vertices])
front_ids = np.flatnonzero(~is_back)
seam = [(i, j) for a, i in enumerate(front_ids) for j in front_ids[a + 1:] if np.allclose(points[i], points[j])]
shared = sum(1 for i in np.flatnonzero(is_back) for j in front_ids if np.allclose(points[i], points[j]))
assert len(seam) == 11 and shared > 0, (len(seam), shared)
draped = (points + np.stack([0 * points[:, 0], 0 * points[:, 0], 4.0 * points[:, 0] ** 2], 1)).astype(np.float32)
cape_copy = blender_writeback.fitted_copy(cape, draped, kk_rig, normals_collection, {})
n, v = corner_normals(cape_copy.data)
surface = np.stack([-8.0 * points[:, 0], 0 * points[:, 0], np.ones(len(points))], 1)
surface = surface / np.linalg.norm(surface, axis=1)[:, None] * np.where(is_back, -1.0, 1.0)[:, None]
error = np.degrees(np.arccos(np.clip(np.einsum('ij,ij->i', n, surface[v]), -1, 1)))
assert error.max() < 4, error.max()          # each side follows its own surface (welding the shells would cancel)
gap = max(np.degrees(np.arccos(np.clip(n[v == i] @ n[v == j].T, -1, 1))).max() for i, j in seam)
assert gap < 0.5, gap                        # the seam's duplicated vertices turn together (per polygon: 7.6)
assert sharp_count(cape_copy.data) == 0

# a body mismatch refuses the write-back and writes nothing
count = len(bpy.data.objects)
try:
    blender_writeback.write_back(run, {'Skirt': part, 'Shoes': shoe}, kk_rig, wrong_obj)
    raise AssertionError('write-back should refuse a wrong KK body')
except ValueError as exc:
    assert 'not the reference KK body' in str(exc)
assert len(bpy.data.objects) == count

# default roles (research catalogs: accessories, wings, bags, hand-held items -> prealign only; bodies -> skip)
expect = {'Shoes': 'PREALIGN', 'Jacket_wing': 'PREALIGN', 'Tiara': 'PREALIGN', 'Halo': 'PREALIGN',
          'Body_base': 'SKIP', 'BeltBag': 'PREALIGN', 'Astraea_Syringe': 'PREALIGN', 'hs03_ring_orbit_L': 'PREALIGN',
          'Mono Akademia_Bag': 'PREALIGN', 'Vespertine_Tail': 'PREALIGN', 'Bodysuit': 'CLEAN', 'Underwear': 'CLEAN',
          'Skirt': 'CLEAN', 'T_shirt': 'CLEAN', 'Mono Akademia_Stocking': 'CLEAN', 'Mono Akademia_Neck': 'CLEAN',
          'Mono Akademia_LegRibbon': 'CLEAN', 'Dress_ACC_A': 'CLEAN'}
roles = {name: ui.default_role(name) for name in expect}
assert roles == expect, roles
# part collection from the rig
scene = bpy.context.scene
scene.kkvrc_garment_fit.garment_rig = rig
assert bpy.ops.kkvrc.garment_fit_parts() == {'FINISHED'}
listed = {it.object.name: it.role for it in scene.kkvrc_garment_fit.parts}
assert listed == {'Shoes': 'PREALIGN', 'Skirt': 'CLEAN'}, listed

# E6 failure messages: a rig that is not a Shinano rig (scene restored), a result that no longer fits its object
bare = bpy.data.objects.new('NotShinano', bpy.data.armatures.new('NotShinano'))
scene.collection.objects.link(bare)
try:
    blender_export.export(bare, [part], [], tmp / 'c' / 'export', case_id='synthetic-c', reference=reference)
    raise AssertionError('a rig without Shinano bones must be refused')
except ValueError as exc:
    assert 'does not look like a Shinano rig' in str(exc), exc
assert abs(part.data.shape_keys.key_blocks['Toe_heels'].value - 0.7) < 1e-7
try:
    blender_writeback.fitted_copy(part, fitted[:-1], kk_rig, bpy.data.collections['synthetic-a.L0'], {})
    raise AssertionError('a result with another vertex count must be refused')
except ValueError as exc:
    assert 'the object changed after the export' in str(exc), exc

# G2.1: the Shinano reference is generated from the user's own Shinano 1.02 import; the add-on ships none of it.
from kk_vrc_cloth_tools.garment_l0 import shinano_reference as sr  # noqa: E402
assert not any(f.name.startswith('shinano-') for f in LIB.iterdir())
assert {'kk-medium.json', 'kk-flat-baseline.json', 'target-body.npz'} <= {f.name for f in LIB.iterdir()}
try:
    blender_export.export(rig, [part], [], tmp / 'd' / 'export', case_id='synthetic-d', reference=tmp / 'nowhere')
    raise AssertionError('an export without a generated reference must be refused')
except ValueError as exc:
    assert 'Shinano reference has not been generated' in str(exc), exc
problems = sr.differences(part)          # only the validated body is accepted (counts and hashes, no geometry)
assert problems and any('vertices' in p for p in problems) and any('topology' in p for p in problems), problems
assert sr.differences(None) and sr.differences(bare)
ref_root = tmp / 'reference-root'
try:
    sr.generate(part, root=ref_root)
    raise AssertionError('a body that is not the validated Shinano body must be refused')
except ValueError as exc:
    assert 'not the validated Shinano body' in str(exc) and 'Nothing was generated' in str(exc), exc
assert not ref_root.exists() and sr.cached(ref_root) is None
folder = ref_root / sr.folder_name()     # the cache counts only when complete
folder.mkdir(parents=True)
(folder / sr.RIG).write_text('{}', encoding='utf-8')
assert sr.cached(ref_root) is None
(folder / sr.PAIR).write_text('{}', encoding='utf-8')
assert sr.cached(ref_root) == folder and folder.name == 'shinano-2e455dc949ed'
# the panel's Fit does not start without a generated reference
default_root = sr.reference_root
sr.reference_root = lambda: tmp / 'no-reference-yet'
try:
    bpy.ops.wm.save_as_mainfile(filepath=str(tmp / 'g21.blend'))
    fp = bpy.context.scene.kkvrc_garment_fit
    fp.garment_rig = rig
    assert bpy.ops.kkvrc.garment_fit_parts() == {'FINISHED'}
    fp.kk_rig, fp.kk_body = kk_rig, body
    try:
        result = bpy.ops.kkvrc.garment_fit_run()
    except RuntimeError:
        result = {'CANCELLED'}
    assert result == {'CANCELLED'} and 'Generate the Shinano reference first' in fp.status, fp.status
    assert not ui._jobs
finally:
    sr.reference_root = default_root

# E5 running fits: each fit is a plain job followed by an application timer, so Cancel, a new run in the same scene,
# opening another file and disabling the add-on all reach its process; a finished fit frees its scene.
import subprocess  # noqa: E402
from kk_vrc_cloth_tools.garment_l0 import process  # noqa: E402


class FakeFit:
    """Stands in for process.FitProcess: a child process that sleeps until stopped, with an empty log."""

    def __init__(self, run_dir, seconds=120):
        self.run_dir, self.lines = Path(run_dir), []
        self.process = subprocess.Popen([sys.executable, '-I', '-c', f'import time; time.sleep({seconds})'],
                                        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))

    def read(self):
        return []

    def poll(self):
        return self.process.poll()

    def stop(self):
        if self.process.poll() is None:
            process.kill_tree(self.process.pid)
            self.process.wait(timeout=15)

    def close(self):
        pass


def start_fake(label, seconds=120):
    job = ui.FitJob(scene.as_pointer(), FakeFit(tmp / label, seconds), 1)
    ui._jobs[job.key] = job
    if not bpy.app.timers.is_registered(ui.poll_jobs):
        bpy.app.timers.register(ui.poll_jobs, first_interval=1.0, persistent=True)
    return job


fp = scene.kkvrc_garment_fit
first = start_fake('job1')
assert bpy.ops.kkvrc.garment_fit_cancel() == {'FINISHED'}
assert first.fit.poll() is not None and scene.as_pointer() not in ui._jobs and 'cancelled' in fp.status
second = start_fake('job2', seconds=0)              # a new run in the same scene, ending without a result
second.fit.process.wait(timeout=60)
assert ui.poll_jobs() is None and not ui._jobs and fp.progress == 'Failed', (fp.progress, fp.status)
third = start_fake('job3')
assert ui.stop_on_load in bpy.app.handlers.load_pre
ui.stop_on_load()                                   # opening another file
assert third.fit.poll() is not None and not ui._jobs and not bpy.app.timers.is_registered(ui.poll_jobs)
fourth = start_fake('job4')

addon_utils.disable('kk_vrc_cloth_tools', default_set=True, handle_error=lambda exc: errors.append(str(exc)))
assert not errors, errors
assert fourth.fit.poll() is not None and not ui._jobs and not bpy.app.timers.is_registered(ui.poll_jobs)
assert ui.stop_on_load not in bpy.app.handlers.load_pre
print('GARMENT_FIT_BLENDER_OK: export, restoration, registration, KK body check, write-back, custom normals, roles, '
      'Shinano reference (no shipped data, refusal, cache, Fit gate), running fits')
