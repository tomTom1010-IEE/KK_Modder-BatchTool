"""Write L0 results back into the scene as fitted copies bound to the KK rig (G2).

The fitted coordinates are world coordinates in the rest space of the research KK body (library
kk-body-reference: o_body_a_0 / bodysuit06COCC evaluated with their rigs in the identity rest pose). The scene's KK
body must match one of them within 0.1 mm when evaluated the same way; otherwise nothing is written (G2 decision 2).

Each processed and prealigned part becomes a copy of its original object:
  - same mesh topology, vertex order, UVs, materials and vertex groups (the weight workflow needs the original and
    the fitted copy to correspond vertex by vertex);
  - shape keys removed (the exported shape-key state is part of the fitted coordinates), modifiers removed;
  - world matrix identity, coordinates = the state's float32 points, read back and compared exactly;
  - custom normals, if the original has them, carried to the fitted geometry vertex by vertex: all corners of a vertex
    turn by one rotation, so corners that shared a normal still share it (no new sharp edges, shading stays smooth)
    and intended splits keep their angles;
  - bound to the KK rig by one Armature modifier (no parent, so the world matrix stays exactly identity), in the
    rest pose (G2 decision 4).
Originals are not changed.
"""
import json
from pathlib import Path

import bpy
import numpy as np
from mathutils import Matrix

LIBRARY = Path(__file__).with_name('library') / 'kk'
SUFFIX = '.L0'


def rig_of(obj):
    return next((m.object for m in obj.modifiers if m.type == 'ARMATURE' and m.object), None)


def body_references():
    meta = json.loads((LIBRARY / 'kk-body-reference.json').read_text(encoding='utf-8'))
    with np.load(LIBRARY / 'kk-body-reference.npz', allow_pickle=False) as d:
        arrays = {k: d[k].astype(float) for k in d.files}
    return meta, arrays


def evaluated_points(obj):
    dg = bpy.context.evaluated_depsgraph_get()
    ev = obj.evaluated_get(dg)
    m = ev.to_mesh(preserve_all_data_layers=True, depsgraph=dg)
    try:
        return np.array([ev.matrix_world @ v.co for v in m.vertices], dtype=float)
    finally:
        ev.to_mesh_clear()


def rest_points(obj):
    """World coordinates of obj with its armature in the identity rest pose (the rig is restored afterwards)."""
    rig = rig_of(obj)
    saved = None
    if rig is not None:
        bones = list(rig.pose.bones) if rig.pose else []
        saved = (rig.data.pose_position, [(b, b.matrix_basis.copy()) for b in bones])
        rig.data.pose_position = 'POSE'
        for b in bones:
            b.matrix_basis = Matrix.Identity(4)
    try:
        bpy.context.view_layer.update()
        return evaluated_points(obj)
    finally:
        if saved is not None:
            rig.data.pose_position = saved[0]
            for b, basis in saved[1]:
                b.matrix_basis = basis
            bpy.context.view_layer.update()


def check_kk_body(body):
    """Compare the scene's KK body with the library references. Returns a report with 'passed' and 'message'."""
    if body is None or body.type != 'MESH':
        return {'passed': False, 'message': 'Choose the KK body mesh (for example o_body_a)'}
    meta, refs = body_references()
    points = rest_points(body)
    rows = {}
    for name, ref in refs.items():
        if len(ref) != len(points):
            rows[name] = {'passed': False, 'vertices': [len(points), len(ref)]}
            continue
        diff = float(np.abs(points - ref).max())
        rows[name] = {'passed': diff <= meta['tolerance_m'], 'max_difference_m': diff}
    match = next((n for n, r in rows.items() if r['passed']), None)
    report = {'passed': match is not None, 'body': body.name, 'vertices': len(points), 'matched_reference': match,
              'rig': rig_of(body).name if rig_of(body) else None, 'references': rows,
              'active_shape_keys': sorted(k.name for k in body.data.shape_keys.key_blocks
                                          if k.value != 0 and k != body.data.shape_keys.reference_key)
              if body.data.shape_keys else []}
    if match:
        report['message'] = f'KK body matches the reference {match}'
    else:
        close = [f"{n}: {r['max_difference_m'] * 1000:.2f} mm" for n, r in rows.items() if 'max_difference_m' in r]
        sizes = [f"{n}: {r['vertices'][1]} vertices" for n, r in rows.items() if 'vertices' in r]
        why = ('largest difference ' + ', '.join(close)) if close else (
            f'{len(points)} vertices; the references have ' + ', '.join(sizes))
        keys = f"; active shape keys: {', '.join(report['active_shape_keys'])}" if report['active_shape_keys'] else ''
        report['message'] = (f'{body.name} is not the reference KK body ({why}{keys}). The fitted garment would not '
                             'sit on it; nothing is written. Use the default KK body at its imported placement.')
    return report


def _corner_normals_world(obj):
    """Final corner normals of the original's base mesh, in world space."""
    mesh = obj.data
    n = np.empty(len(mesh.loops) * 3, dtype=np.float32)
    mesh.corner_normals.foreach_get('vector', n)
    normal_matrix = np.asarray(obj.matrix_world.to_3x3().inverted().transposed(), dtype=float)
    world = n.reshape(-1, 3).astype(float) @ normal_matrix.T
    return world / np.maximum(np.linalg.norm(world, axis=1), 1e-15)[:, None]


def _corners(mesh):
    """Per corner (in Blender's corner order): its vertex and its polygon; and the polygons' corner ranges."""
    loop_start = np.empty(len(mesh.polygons), dtype=np.int64); mesh.polygons.foreach_get('loop_start', loop_start)
    loop_total = np.empty(len(mesh.polygons), dtype=np.int64); mesh.polygons.foreach_get('loop_total', loop_total)
    verts = np.empty(len(mesh.loops), dtype=np.int64); mesh.loops.foreach_get('vertex_index', verts)
    polygon_rows = np.repeat(np.arange(len(mesh.polygons)), loop_total)
    position = np.arange(len(polygon_rows)) - np.repeat(np.cumsum(loop_total) - loop_total, loop_total)
    polygon = np.empty(len(mesh.loops), dtype=np.int64)
    polygon[loop_start[polygon_rows] + position] = polygon_rows
    return verts, polygon, loop_start, loop_total


def _area_vectors(points, verts, loop_start, loop_total):
    """Polygon normals scaled by area (Newell's method; twice the area, which does not matter for weighting)."""
    out = np.zeros((len(loop_start), 3))
    for k in range(int(loop_total.max()) if len(loop_total) else 0):
        has = loop_total > k
        pa = points[verts[loop_start[has] + k]]
        pb = points[verts[loop_start[has] + (k + 1) % loop_total[has]]]
        out[has] += np.stack(((pa[:, 1] - pb[:, 1]) * (pa[:, 2] + pb[:, 2]),
                              (pa[:, 2] - pb[:, 2]) * (pa[:, 0] + pb[:, 0]),
                              (pa[:, 0] - pb[:, 0]) * (pa[:, 1] + pb[:, 1])), axis=1)
    return out


def _unit(vectors):
    return vectors / np.maximum(np.linalg.norm(vectors, axis=1), 1e-20)[:, None]


def _vertex_area_normals(points, verts, polygon, loop_start, loop_total, count):
    """Unnormalized vertex normals: the area vectors of the polygons around each vertex, summed."""
    out = np.zeros((count, 3))
    np.add.at(out, verts, _area_vectors(points, verts, loop_start, loop_total)[polygon])
    return out


def _split_partners(points, own):
    """Pairs (vertex, partner) of coincident vertices whose own normals point the same way: split copies of one
    surface point, which must turn together. Coincident vertices of opposite orientation (a double-sided garment made
    of two shells) are not paired."""
    _unique, group = np.unique(np.round(points, 7), axis=0, return_inverse=True)
    group = np.asarray(group).ravel()
    order = np.argsort(group, kind='stable')
    bounds = np.flatnonzero(np.r_[True, group[order][1:] != group[order][:-1], True])
    direction = _unit(own)
    pairs = [(v, u) for s, e in zip(bounds[:-1], bounds[1:]) if e - s > 1
             for v in order[s:e] for u in order[s:e] if u != v and direction[u] @ direction[v] > 0]
    return np.array(pairs, dtype=np.int64).reshape(-1, 2)


def _rotate(vectors, n0, n1):
    """Minimal rotation taking unit n0 to unit n1 (per row), applied to vectors (Rodrigues)."""
    axis = np.cross(n0, n1)
    s = np.linalg.norm(axis, axis=1)
    c = np.einsum('ij,ij->i', n0, n1)
    k = axis / np.maximum(s, 1e-20)[:, None]
    v = vectors
    out = v * c[:, None] + np.cross(k, v) * s[:, None] + k * np.einsum('ij,ij->i', k, v)[:, None] * (1 - c)[:, None]
    return np.where((s > 1e-12)[:, None], out, v)


def transported_custom_normals(original, fitted_points):
    """Corner normals of the original, carried to the fitted geometry vertex by vertex.

    Every corner of a vertex turns by the same rotation: the minimal one taking the vertex's area-weighted normal on
    the original geometry to its normal on the fitted geometry (split copies of a point summed together). Corners that
    shared a normal keep sharing it, so no edge becomes sharp and shading stays continuous; intended splits (sharp
    edges, authored normals) keep their angles. A vertex without a defined normal keeps its corner normals.
    (G2: a rotation per polygon turned the corners of one vertex differently, split almost every edge and showed as
    grid-like shading; user report 02/12/2026.)
    """
    mesh = original.data
    if not mesh.has_custom_normals:
        return None
    base = np.empty(len(mesh.vertices) * 3, dtype=np.float32); mesh.vertices.foreach_get('co', base)
    m = np.asarray(original.matrix_world, dtype=float)
    base_world = base.reshape(-1, 3).astype(float) @ m[:3, :3].T + m[:3, 3]
    fitted = np.asarray(fitted_points, dtype=float)
    corners = _corner_normals_world(original)
    verts, polygon, loop_start, loop_total = _corners(mesh)
    own0 = _vertex_area_normals(base_world, verts, polygon, loop_start, loop_total, len(mesh.vertices))
    own1 = _vertex_area_normals(fitted, verts, polygon, loop_start, loop_total, len(mesh.vertices))
    partners = _split_partners(base_world, own0)
    n0, n1 = own0.copy(), own1.copy()
    np.add.at(n0, partners[:, 0], own0[partners[:, 1]])
    np.add.at(n1, partners[:, 0], own1[partners[:, 1]])
    rotated = _rotate(corners, _unit(n0)[verts], _unit(n1)[verts])
    return rotated / np.maximum(np.linalg.norm(rotated, axis=1), 1e-15)[:, None]


def fitted_copy(original, points, kk_rig, collection, info):
    points = np.asarray(points, dtype=np.float32)
    if len(original.data.vertices) != len(points):
        raise ValueError(f'{original.name}: the result has {len(points)} vertices, the object {len(original.data.vertices)}; '
                         'the object changed after the export')
    custom = transported_custom_normals(original, points)
    obj = original.copy()
    obj.data = original.data.copy()
    obj.name = original.name + SUFFIX
    obj.data.name = original.data.name + SUFFIX
    obj.animation_data_clear()
    if obj.data.shape_keys:
        obj.shape_key_clear()
    obj.modifiers.clear()
    obj.parent = None
    obj.matrix_world = Matrix.Identity(4)
    obj.data.vertices.foreach_set('co', points.ravel())
    obj.data.update()
    if custom is not None:
        obj.data.normals_split_custom_set(custom.tolist())
    for c in list(obj.users_collection):
        c.objects.unlink(obj)
    collection.objects.link(obj)
    # No parent: a parent inverse would not reproduce the identity world matrix exactly. The Armature modifier alone
    # binds the copy to the KK rig, as the weight workflow expects (one Armature modifier, the body's rig).
    modifier = obj.modifiers.new('Armature', 'ARMATURE')
    modifier.object = kk_rig
    back = np.empty(len(points) * 3, dtype=np.float32)
    obj.data.vertices.foreach_get('co', back)
    if not np.array_equal(back.reshape(-1, 3), points) or obj.matrix_world != Matrix.Identity(4):
        raise RuntimeError(f'{obj.name}: written coordinates differ from the result')
    obj['kkvrc_garment_fit'] = json.dumps({**info, 'original': original.name,
                                           'custom_normals': 'rotated per polygon' if custom is not None else 'none'},
                                          ensure_ascii=False)
    return obj


def write_back(run_dir, originals, kk_rig, kk_body):
    """originals: {part id: original object}. Returns (new objects {id: obj}, report)."""
    run_dir = Path(run_dir)
    if kk_rig is None or kk_rig.type != 'ARMATURE':
        raise ValueError('Choose the KK armature')
    body = check_kk_body(kk_body)
    if not body['passed']:
        raise ValueError(body['message'])
    job = json.loads((run_dir / 'job.json').read_text(encoding='utf-8'))
    states = run_dir / 'result' / 'states'
    with np.load(states / 'L0.npz', allow_pickle=False) as d:
        main = {k: d[k].copy() for k in d.files}
    aux = {}
    if (states / 'L0-aux.npz').exists():
        with np.load(states / 'L0-aux.npz', allow_pickle=False) as d:
            aux = {k: d[k].copy() for k in d.files}
    missing = [it['id'] for it in job['items'] + job.get('auxiliary', []) if it['id'] not in originals]
    if missing:
        raise ValueError('Original objects not found in the scene: ' + ', '.join(missing))
    run = json.loads((run_dir / 'result' / 'reports' / 'run.json').read_text(encoding='utf-8'))
    info = {'run': str(run_dir), 'case': job['case_id'], 'preset': run.get('preset'), 'base': run.get('base')}
    name = f"{job['case_id']}{SUFFIX}"
    collection = bpy.data.collections.get(name) or bpy.data.collections.new(name)
    if collection.name not in bpy.context.scene.collection.children:
        bpy.context.scene.collection.children.link(collection)
    offsets = main['offsets']
    created = {}
    for i, it in enumerate(job['items']):
        labels = main['part_labels'][offsets[i]:offsets[i + 1]]
        if not np.all(labels == it['id']):
            raise RuntimeError(f"State part labels do not match the job at {it['id']}")
        created[it['id']] = fitted_copy(originals[it['id']], main['points'][offsets[i]:offsets[i + 1]], kk_rig,
                                        collection, {**info, 'role': 'cleaned'})
    for it in job.get('auxiliary', []):
        created[it['id']] = fitted_copy(originals[it['id']], aux[it['id']], kk_rig, collection,
                                        {**info, 'role': 'prealigned only'})
    report = {'body': body, 'collection': collection.name, 'objects': {k: o.name for k, o in created.items()}}
    (run_dir / 'writeback.json').write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding='utf-8')
    return created, report
