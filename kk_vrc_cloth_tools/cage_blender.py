"""Blender adapter for independent baseline-body cages and reusable mesh fitting.

Bootstrapping a cage may READ skeletal landmarks and body group labels. Stored
profiles and deformation bindings are geometry-only and do not import bone rules.
Original bodies, garments, weights, shape keys and rigs are never edited here.
"""
import json
from pathlib import Path

import bpy
import numpy as np
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree

from . import bone_names, bone_rules, vrc_bone_rules, vrc_kk_mapping
from . import cage_profiles as profiles, cage_field

DIGITS = ('THUMB', 'INDEX', 'MIDDLE', 'RING', 'LITTLE')
_KK_SEMANTICS = {name: semantic for semantic, name in vrc_kk_mapping.KK_BODY_SEMANTIC_TARGETS.items()}


def mesh_only(obj):
    if obj is None or obj.type != 'MESH':
        raise ValueError('Choose a mesh object')
    if bpy.context.mode != 'OBJECT':
        raise ValueError('Leave Edit/Pose Mode before capturing geometry')


def rig_of(obj):
    return next((m.object for m in obj.modifiers if m.type == 'ARMATURE' and m.object), None)


def _geometry_region(name, rig=None):
    """Read-only initialization hint; never classifies retained dynamic weights."""
    visited = set()
    while name and name not in visited:
        visited.add(name)
        semantic = (bone_names.lookup(_KK_SEMANTICS, name)
                    or bone_names.lookup(vrc_bone_rules.VRC_BODY_SEMANTICS, name) or '')
        for digit in DIGITS:
            if semantic.startswith(digit + '_'):
                return 'DIGIT_' + digit + '_' + semantic[-1]
        if semantic.startswith('HAND_'):
            return semantic
        rule = bone_names.lookup(bone_rules.KK_STANDARD_BODY_BONES, name)
        if rule is None:
            rule = bone_names.lookup(vrc_bone_rules.VRC_STANDARD_BODY_BONES, name)
        if rule is not None:
            if rule.side and 'breast' in rule.regions:
                return 'CHEST_' + rule.side
            if rule.side and 'hand' in rule.regions:
                return 'HAND_' + rule.side
            if rule.side and 'arm' in rule.regions:
                return 'ARM_' + rule.side
            if rule.side and 'leg' in rule.regions:
                return 'LEG_' + rule.side
            if {'torso', 'breast', 'butt', 'root'} & rule.regions:
                return 'TORSO'
        parent = rig.data.bones.get(name).parent if rig and name in rig.data.bones else None
        name = parent.name if parent else None
    return None


def _regions(obj, mesh):
    rig = rig_of(obj)
    groups = {g.index: _geometry_region(g.name, rig) for g in obj.vertex_groups}
    labels = []
    unknown = 0
    for vertex in mesh.vertices:
        totals = {}
        for item in vertex.groups:
            region = groups.get(item.group)
            if region:
                totals[region] = totals.get(region, 0.) + item.weight
        labels.append(max(totals, key=totals.get) if totals else 'TORSO')
        unknown += not bool(totals)
    return labels, unknown


def capture(obj):
    mesh_only(obj)
    depsgraph = bpy.context.evaluated_depsgraph_get()
    evaluated = obj.evaluated_get(depsgraph)
    mesh = evaluated.to_mesh(preserve_all_data_layers=True, depsgraph=depsgraph)
    try:
        points = np.array([evaluated.matrix_world @ v.co for v in mesh.vertices], dtype=float)
        faces = [list(p.vertices) for p in mesh.polygons]
        regions, unknown = _regions(obj, mesh)
        return {
            'points': points, 'faces': faces, 'regions': regions,
            'metadata': {'object': obj.name, 'mesh': obj.data.name,
                         'matrix_world': [list(r) for r in obj.matrix_world],
                         'shape_keys': {k.name: float(k.value) for k in obj.data.shape_keys.key_blocks} if obj.data.shape_keys else {},
                         'unclassified_vertices': unknown,
                         'geometry_fingerprint': profiles.array_digest(points),
                         'modifiers': [{'name': m.name, 'type': m.type, 'enabled': m.show_viewport} for m in obj.modifiers]},
        }
    finally:
        evaluated.to_mesh_clear()


def _tree(snapshot, region=None):
    faces = snapshot['faces']
    if region is not None:
        labels = snapshot['regions']
        # Admit transition faces as well as region interiors. Opposite limbs
        # remain excluded; connectivity is retained at shoulder/hip interfaces.
        faces = [f for f in faces if any(labels[i] == region for i in f)]
    if not faces:
        raise ValueError('Body has no surface in geometry region ' + str(region))
    return BVHTree.FromPolygons(snapshot['points'].tolist(), faces, all_triangles=False)


def nearest_samples(points, snapshot, regions=None):
    labels = regions if regions is not None else [None] * len(points)
    trees = {r: _tree(snapshot, r) for r in set(labels)}
    closest = []; normals = []; distances = []
    for point, region in zip(points, labels):
        hit, normal, face, distance = trees[region].find_nearest(Vector(point))
        if hit is None:
            raise ValueError('No reference surface sample in ' + str(region))
        closest.append(list(hit)); normals.append(list(normal)); distances.append(float(distance))
    return np.asarray(closest), np.asarray(normals), np.asarray(distances)


def surface_coverage(points, faces, reference, mask=None):
    """Body-to-proxy distance detects missing patches that control fit misses."""
    tree = BVHTree.FromPolygons(np.asarray(points).tolist(), faces)
    indices = np.arange(len(reference['points']))
    if mask is not None:
        indices = indices[np.asarray(mask, bool)]
    if not len(indices):
        raise ValueError('No body samples for proxy coverage review')
    distance = np.array([tree.find_nearest(Vector(reference['points'][i]))[3] for i in indices])
    worst = np.argsort(distance)[-8:]
    return {'sample_count': len(indices), 'distance_quantiles': np.quantile(distance, [.5, .9, .99, 1.]).tolist(),
            'worst_samples': [{'body_vertex': int(indices[i]), 'distance': float(distance[i])} for i in worst],
            'interpretation': 'Surface coverage diagnostic; not collision clearance'}


def landmarks(obj):
    """Infer a finite anatomical scaffold once, then store only its coordinates.

KK's foot rotation pivot is not the ankle landmark. Use leg03 for that geometric
joint, independently of the existing motion/weight mapping's FOOT hint.
"""
    rig = rig_of(obj)
    if not rig:
        raise ValueError('Automatic cage initialization requires a body armature; manually maintained cages need no rig')
    actual = set(rig.data.bones.keys())
    semantic_names = {}
    for name, semantic in vrc_bone_rules.VRC_BODY_SEMANTICS.items():
        found = bone_names.resolve(name, actual)
        if found:
            semantic_names.setdefault(semantic, found)
    for semantic, name in vrc_kk_mapping.KK_BODY_SEMANTIC_TARGETS.items():
        found = bone_names.resolve(name, actual)
        if found:
            semantic_names[semantic] = found
    result = {}
    aliases = {'NECK': 'NECK', 'CHEST': 'CHEST'}
    for side in ('L', 'R'):
        aliases.update({f'SHOULDER_{side}': f'UPPER_ARM_{side}', f'ELBOW_{side}': f'LOWER_ARM_{side}',
                        f'WRIST_{side}': f'HAND_{side}', f'HIP_{side}': f'UPPER_LEG_{side}',
                        f'KNEE_{side}': f'LOWER_LEG_{side}', f'ANKLE_{side}': f'FOOT_{side}', f'TOE_{side}': f'TOES_{side}'})
        for digit in DIGITS:
            for joint in ('PROXIMAL', 'INTERMEDIATE', 'DISTAL'):
                semantic = f'{digit}_{joint}_{side}'
                if semantic in semantic_names:
                    aliases[semantic] = semantic
    for label, semantic in aliases.items():
        name = semantic_names.get(semantic)
        if label.startswith('ANKLE_'):
            name = bone_names.resolve('cf_j_leg03_' + label[-1], actual) or name
        if not name:
            raise ValueError('Missing anatomical cage landmark: ' + label)
        result[label] = np.array(rig.matrix_world @ rig.pose.bones[name].head, dtype=float)
    result['PELVIS'] = (result['HIP_L'] + result['HIP_R']) * .5
    for side in ('L', 'R'):
        for digit in DIGITS:
            a, b = f'{digit}_INTERMEDIATE_{side}', f'{digit}_DISTAL_{side}'
            if a in result and b in result:
                result[f'{digit}_TIP_{side}'] = result[b] + .7 * (result[b] - result[a])
    # Chest surfaces have different proportions and bone layouts between bodies.
    # Bootstrap these patches from measured surface extent, not nipple/bust pivots.
    snapshot = capture(obj)
    frame, _ = _frame(result['PELVIS'], result['NECK'], _forward(result))
    for side in ('L', 'R'):
        mask = np.asarray(snapshot['regions']) == 'CHEST_' + side
        if mask.sum() >= 4:
            coordinates = snapshot['points'][mask] @ frame.T
            lower, upper = np.quantile(coordinates, [.02, .98], axis=0)
            result['CHEST_CENTER_' + side] = ((lower + upper) * .5) @ frame
            result['CHEST_EXTENT_' + side] = np.maximum(upper - lower, 1e-6)
    return result


def _frame(a, b, forward):
    axis = b - a
    length = np.linalg.norm(axis)
    if length < 1e-9:
        raise ValueError('Coincident anatomical landmarks')
    axis /= length
    normal = forward - axis * np.dot(forward, axis)
    if np.linalg.norm(normal) < 1e-8:
        auxiliary = np.eye(3)[np.argmin(abs(axis))]
        normal = auxiliary - axis * np.dot(auxiliary, axis)
    normal /= np.linalg.norm(normal)
    return np.stack((axis, normal, np.cross(axis, normal))), length


def _forward(lm):
    up = lm['NECK'] - lm['PELVIS']
    left = lm['SHOULDER_L'] - lm['SHOULDER_R']
    forward = np.cross(left, up)
    return forward / np.linalg.norm(forward)


def scaffold_warp(points, region_labels, source, target):
    """Positive-scale local frame initialization; no imported bone-axis reuse."""
    result = np.empty_like(points)
    src_forward, dst_forward = _forward(source), _forward(target)
    transverse_scale = np.linalg.norm(target['NECK'] - target['PELVIS']) / np.linalg.norm(source['NECK'] - source['PELVIS'])
    for region in set(region_labels):
        if region.startswith('CHEST_'):
            side = region[-1]
            center, extent = 'CHEST_CENTER_' + side, 'CHEST_EXTENT_' + side
            if any(k not in lm for lm in (source, target) for k in (center, extent)):
                raise ValueError('Missing geometry-derived chest scaffold for ' + side)
            sf, _ = _frame(source['PELVIS'], source['NECK'], src_forward)
            tf, _ = _frame(target['PELVIS'], target['NECK'], dst_forward)
            mask = np.asarray(region_labels) == region
            local = (points[mask] - source[center]) @ sf.T
            result[mask] = target[center] + (local * (target[extent] / source[extent])) @ tf
            continue
        if region == 'TORSO':
            segments = [('PELVIS', 'CHEST'), ('CHEST', 'NECK')]
        elif region.startswith('ARM_'):
            side = region[-1]
            segments = [(f'SHOULDER_{side}', f'ELBOW_{side}'), (f'ELBOW_{side}', f'WRIST_{side}')]
        elif region.startswith('HAND_'):
            side = region[-1]
            segments = [(f'WRIST_{side}', f'MIDDLE_PROXIMAL_{side}')]
        elif region.startswith('DIGIT_'):
            _, digit, side = region.split('_')
            joints = [f'{digit}_{joint}_{side}' for joint in ('PROXIMAL', 'INTERMEDIATE', 'DISTAL', 'TIP')]
            segments = list(zip(joints, joints[1:]))
        elif region.startswith('LEG_'):
            side = region[-1]
            segments = [(f'HIP_{side}', f'KNEE_{side}'), (f'KNEE_{side}', f'ANKLE_{side}'), (f'ANKLE_{side}', f'TOE_{side}')]
        else:
            raise ValueError('Unknown scaffold region: ' + region)
        mask = np.asarray(region_labels) == region
        p = points[mask]
        outputs = []; weights = []
        for a, b in segments:
            sf, sl = _frame(source[a], source[b], src_forward)
            tf, tl = _frame(target[a], target[b], dst_forward)
            local = (p - source[a]) @ sf.T
            nearest = source[a] + np.clip(local[:, 0] / sl, 0, 1)[:, None] * (source[b] - source[a])
            distance = np.linalg.norm(p - nearest, axis=1)
            w = 1 / (distance ** 2 + (.12 * sl) ** 2) ** 2
            local *= np.array([tl / sl, transverse_scale, transverse_scale])
            outputs.append(target[a] + local @ tf)
            weights.append(w)
        w = np.asarray(weights).T
        w /= w.sum(1)[:, None]
        result[mask] = np.einsum('vs,svi->vi', w, np.asarray(outputs))
    return result


def _triangles(faces):
    return np.array([(f[0], f[i], f[i + 1]) for f in faces for i in range(1, len(f) - 1)], dtype=int)


def _crosses(points, triangles):
    p = points[triangles]
    return np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0])


def _edges(faces):
    return np.array(sorted({tuple(sorted((a, b))) for face in faces for a, b in zip(face, face[1:] + face[:1])}), dtype=int)


def _clean_proxy(points, faces, regions):
    """Clean the initial template only, before stable point IDs are assigned."""
    tolerance = np.linalg.norm(np.ptp(points, axis=0)) * 1e-7
    keys = np.rint(points / tolerance).astype(np.int64)
    lookup = {}; kept = []; remap = []
    for index, key in enumerate(map(tuple, keys)):
        if key not in lookup:
            lookup[key] = len(kept); kept.append(index)
        remap.append(lookup[key])
    vertices = points[kept]; labels = np.asarray(regions)[kept]
    clean = []; seen = set()
    for face in faces:
        mapped = [remap[i] for i in face]
        if len(set(mapped)) != len(mapped):
            continue
        key = tuple(sorted(mapped))
        if key in seen:
            continue
        if np.linalg.norm(np.cross(vertices[mapped[1]] - vertices[mapped[0]], vertices[mapped[2]] - vertices[mapped[0]])) < tolerance ** 2:
            continue
        clean.append(mapped); seen.add(key)
    adjacency = [set() for _ in vertices]
    for face in clean:
        for a, b in zip(face, face[1:] + face[:1]):
            adjacency[a].add(b); adjacency[b].add(a)
    remaining = set(range(len(vertices))); components = []
    while remaining:
        stack = [remaining.pop()]; component = []
        while stack:
            current = stack.pop(); component.append(current)
            new = adjacency[current] & remaining
            remaining.difference_update(new); stack.extend(new)
        components.append(component)
    # Skin sections such as breast patches can be disconnected from the largest
    # component. Keep every component with enough controls for the local field;
    # never infer that a smaller connected component is an irrelevant fragment.
    admitted = {v for component in components if len(component) >= 4 for v in component}
    order = sorted(admitted); index_map = {old: new for new, old in enumerate(order)}
    clean = [[index_map[i] for i in face] for face in clean if all(i in admitted for i in face)]
    return vertices[order], clean, labels[order].tolist(), {
        'input_controls': len(points), 'retained_controls': len(order),
        'welded_duplicates': len(points) - len(kept),
        'component_control_counts': sorted(map(len, components), reverse=True),
        'discarded_minor_component_vertices': len(vertices) - len(order)}


def fit_surface_proxy(seed, faces, regions, reference, *, iterations=12, smoothness=.25):
    """Conservative surface fit with graph-regularized displacement.

Reduces newly reversed triangles relative to each preceding step through local
step reduction. Unresolved distances/reversals are reported, not certified.
"""
    p = np.asarray(seed, float).copy()
    edges = _edges(faces)
    a, b = edges.T
    degree = np.bincount(edges.ravel(), minlength=len(p))
    tri = _triangles(faces)
    reference_cross = _crosses(seed, tri)
    initial_area2 = np.linalg.norm(reference_cross, axis=1)
    area2 = initial_area2
    constrained = area2 > max(area2.max() * 1e-10, 1e-15)
    last_bad = 0
    for _ in range(iterations):
        closest, _, _ = nearest_samples(p, reference, regions)
        displacement = closest - seed
        accum = np.zeros_like(p)
        np.add.at(accum, a, displacement[b]); np.add.at(accum, b, displacement[a])
        neighbor = accum / np.maximum(degree, 1)[:, None]
        proposed = .5 * p + .5 * (seed + (1 - smoothness) * displacement + smoothness * neighbor)
        # Compare to the preceding step, allowing a valid surface to rotate more
        # than 90 degrees over several steps (e.g. a posed forefoot). A fixed
        # world-normal test incorrectly blocks such rotations.
        reference_cross = _crosses(p, tri)
        area2 = np.linalg.norm(reference_cross, axis=1)
        # Fix local inversions without preventing unrelated parts from fitting.
        for attempt in range(14):
            cross = _crosses(proposed, tri)
            bad = constrained & ((np.einsum('vi,vi->v', cross, reference_cross) <= area2 ** 2 * 1e-5)
                                 | (np.linalg.norm(cross, axis=1) < initial_area2 * .02))
            if not bad.any():
                break
            affected = np.unique(tri[bad])
            proposed[affected] = (proposed[affected] + p[affected]) * .5
        last_bad = int(bad.sum())
        if last_bad:
            proposed[np.unique(tri[bad])] = p[np.unique(tri[bad])]
        p = proposed
    _, _, distances = nearest_samples(p, reference, regions)
    ratio = np.linalg.norm(_crosses(p, tri), axis=1) / np.maximum(initial_area2, 1e-15)
    return p, {'surface_distance_quantiles': np.quantile(distances, [.5, .9, .99, 1.]).tolist(),
               'surface_distance_by_region': {r: np.quantile(distances[np.asarray(regions) == r], [.5, .9, 1.]).tolist() for r in sorted(set(regions))},
               'triangle_area_ratio_quantiles': np.quantile(ratio, [0, .01, .5, .99, 1.]).tolist(),
               'last_rejected_triangle_count': last_bad, 'status': 'REVIEW_REQUIRED'}


def make_target_profile(body, feet_body, *, profile_id='kk-baseline', template_id='humanoid-surface-v1', ratio=.20):
    """Create the shared topology from the reviewed target reference on a copy.

The foot substitution uses the actual target body's surface with an ankle blend.
Neither reference body is altered. Decimation is confined to the proxy copy.
"""
    mesh_only(body); mesh_only(feet_body)
    if not 0.02 <= ratio <= 1:
        raise ValueError('Cage decimation ratio must be in [0.02, 1]')
    source_capture = capture(body); feet_capture = capture(feet_body)
    lm = landmarks(body)
    active = bpy.context.view_layer.objects.active
    selected = list(bpy.context.selected_objects)
    depsgraph = bpy.context.evaluated_depsgraph_get()
    # The normal body supplies the shared foot topology. Projecting a template's
    # separated toe topology onto a different combined foot can collapse faces.
    temporary = feet_body.copy()
    temporary.data = bpy.data.meshes.new_from_object(feet_body.evaluated_get(depsgraph), preserve_all_data_layers=True, depsgraph=depsgraph)
    temporary.modifiers.clear()
    temporary.parent = None
    temporary.matrix_world = feet_body.matrix_world.copy()
    temporary.hide_viewport = False
    bpy.context.scene.collection.objects.link(temporary)
    try:
        for obj in selected:
            obj.select_set(False)
        temporary.select_set(True)
        bpy.context.view_layer.objects.active = temporary
        modifier = temporary.modifiers.new('Proxy topology only', 'DECIMATE')
        modifier.ratio = ratio
        modifier.use_collapse_triangulate = True
        bpy.ops.object.modifier_apply(modifier=modifier.name)
        points = np.array([temporary.matrix_world @ v.co for v in temporary.data.vertices], dtype=float)
        faces = [list(p.vertices) for p in temporary.data.polygons]
        regions, unknown = _regions(temporary, temporary.data)
    finally:
        data = temporary.data
        bpy.data.objects.remove(temporary, do_unlink=True)
        if data.users == 0:
            bpy.data.meshes.remove(data)
        for obj in selected:
            obj.select_set(True)
        bpy.context.view_layer.objects.active = active
    shape_samples, _, _ = nearest_samples(points, source_capture, regions)
    shape_fraction = np.ones(len(points))
    foot_counts = {}
    for side in ('L', 'R'):
        ankle = lm['ANKLE_' + side]; knee = lm['KNEE_' + side]
        up = (knee - ankle) / np.linalg.norm(knee - ankle)
        height = (points - ankle) @ up
        band = .12 * np.linalg.norm(knee - ankle)
        mask = (np.asarray(regions) == 'LEG_' + side) & (height < band)
        alpha = np.clip(height[mask] / band, 0, 1)
        shape_fraction[mask] = alpha * alpha * (3 - 2 * alpha)
        foot_counts[side] = int(mask.sum())
    points += shape_fraction[:, None] * (shape_samples - points)
    points, faces, regions, cleanup = _clean_proxy(points, faces, regions)
    def feet_mask(snapshot):
        mask = np.zeros(len(snapshot['points']), bool)
        for side in ('L', 'R'):
            ankle, knee = lm['ANKLE_' + side], lm['KNEE_' + side]
            length = np.linalg.norm(knee - ankle)
            height = (snapshot['points'] - ankle) @ ((knee - ankle) / length)
            mask |= (np.asarray(snapshot['regions']) == 'LEG_' + side) & (height < .12 * length)
        return mask
    metadata = {'reference_body': source_capture['metadata'], 'feet_reference': feet_capture['metadata'],
                'landmarks': {k: v.tolist() for k, v in lm.items()},
                'foot_reference_blended_controls': foot_counts, 'unclassified_controls': unknown,
                'topology_reference': feet_capture['metadata']['object'], 'proxy_cleanup': cleanup,
                'coverage_report': {
                    'shape_template_nonfoot': surface_coverage(points, faces, source_capture, ~feet_mask(source_capture)),
                    'normal_feet': surface_coverage(points, faces, feet_capture, feet_mask(feet_capture))},
                'purpose': 'Current baseline geometry only; no body-slider sampling',
                'status': 'REVIEW_REQUIRED', 'ratio': ratio}
    return profiles.make(profile_id, template_id, points, faces, regions, metadata=metadata,
                         unit_scale=bpy.context.scene.unit_settings.scale_length)


def transport_surface_state(points, source, target, regions):
    """Carry an initialized proxy through a known same-body shape-key change.

Only this intra-body step uses identical topology. Source and target avatars do
not need matching topology. Triangle frames carry small off-surface offsets.
"""
    if source['faces'] != target['faces'] or len(source['points']) != len(target['points']):
        raise ValueError('Source shape-key evaluation changed topology; review the cage initialization manually')
    tri = _triangles(source['faces'])
    def frames(snapshot):
        t = snapshot['points'][tri]
        e1, e2 = t[:, 1] - t[:, 0], t[:, 2] - t[:, 0]
        normal = np.cross(e1, e2)
        area2 = np.linalg.norm(normal, axis=1)
        normal /= np.maximum(np.sqrt(area2), 1e-15)[:, None]
        return np.stack((e1, e2, normal), axis=2), area2
    before, source_area = frames(source)
    after, target_area = frames(target)
    extent = np.linalg.norm(np.ptp(source['points'], axis=0))
    good = (source_area > extent ** 2 * 1e-12) & (target_area > extent ** 2 * 1e-12)
    tri, before, after = tri[good], before[good], after[good]
    inverse = np.linalg.inv(before)
    labels = np.asarray(source['regions'])
    trees = {}
    for region in set(regions):
        admitted = np.flatnonzero(np.any(labels[tri] == region, axis=1))
        if not len(admitted):
            raise ValueError('No nondegenerate source shape triangles in ' + region)
        trees[region] = (BVHTree.FromPolygons(source['points'].tolist(), tri[admitted].tolist(),
                                             all_triangles=True), admitted)
    output = np.empty_like(np.asarray(points, float))
    for row, (point, region) in enumerate(zip(points, regions)):
        tree, indices = trees[region]
        _, _, face, _ = tree.find_nearest(Vector(point))
        if face is None:
            raise ValueError('No shape transport surface sample')
        index = indices[face]
        coordinates = inverse[index] @ (point - source['points'][tri[index, 0]])
        output[row] = target['points'][tri[index, 0]] + after[index] @ coordinates
    return output


def make_source_profile(target_template, body, *, profile_id):
    profiles.validate(target_template)
    if not np.isclose(target_template['unit_scale'], bpy.context.scene.unit_settings.scale_length):
        raise ValueError('Scene units differ from the target cage profile')
    snapshot = capture(body)
    source_lm = landmarks(body)
    target_lm = {k: np.asarray(v, float) for k, v in target_template['metadata']['landmarks'].items()}
    reference = snapshot
    seed_landmarks = source_lm
    shape_keys = body.data.shape_keys
    bootstrap = bool(shape_keys and shape_keys.use_relative
                     and any(abs(k.value) > 1e-8 and not k.mute for k in shape_keys.key_blocks[1:]))
    temporary = None
    try:
        if bootstrap:
            # Fit a neutral copy first. A heel shape can rotate a forefoot enough
            # that direct nearest-surface fitting finds the wrong side. Transport
            # through the body's own shape correspondence instead; the live body
            # and its active baseline are never changed.
            temporary = body.copy(); temporary.data = body.data.copy()
            temporary.name = body.name + '.CageBasisTemporary'
            bpy.context.scene.collection.objects.link(temporary)
            temporary.data.shape_keys.animation_data_clear()
            for key in temporary.data.shape_keys.key_blocks:
                key.value = 0
            bpy.context.view_layer.update()
            reference = capture(temporary)
            seed_landmarks = landmarks(temporary)
        seed = scaffold_warp(np.asarray(target_template['points']), target_template['regions'], target_lm, seed_landmarks)
        points, report = fit_surface_proxy(seed, target_template['faces'], target_template['regions'], reference)
        if bootstrap:
            points = transport_surface_state(points, reference, snapshot, target_template['regions'])
            _, _, distance = nearest_samples(points, snapshot, target_template['regions'])
            report['basis_surface_distance_quantiles'] = report['surface_distance_quantiles']
            report['surface_distance_quantiles'] = np.quantile(distance, [.5, .9, .99, 1.]).tolist()
            report['surface_distance_by_region'] = {r: np.quantile(distance[np.asarray(target_template['regions']) == r], [.5, .9, 1.]).tolist() for r in sorted(set(target_template['regions']))}
            report['shape_transport'] = 'Neutral temporary copy to captured current shape; body triangle correspondence'
    finally:
        if temporary is not None:
            data = temporary.data
            bpy.data.objects.remove(temporary, do_unlink=True)
            if data.users == 0:
                bpy.data.meshes.remove(data)
    metadata = {'reference_body': snapshot['metadata'], 'landmarks': {k: v.tolist() for k, v in source_lm.items()},
                'fit_report': report, 'status': 'REVIEW_REQUIRED', 'initialized_from': target_template['profile_id']}
    profile = profiles.make(profile_id, target_template['template_id'], points, target_template['faces'],
                            target_template['regions'], point_ids=target_template['point_ids'], metadata=metadata,
                            unit_scale=target_template['unit_scale'])
    report['field_diagnostics'] = cage_field.inspect_pair(profile, target_template)
    report['body_to_proxy_coverage'] = surface_coverage(points, target_template['faces'], snapshot)
    return profile


def display_profile(profile, collection=None):
    profiles.validate(profile)
    if collection is None:
        collection = bpy.data.collections.new('Geometry Cage Library')
        bpy.context.scene.collection.children.link(collection)
    mesh = bpy.data.meshes.new(profile['profile_id'] + '.CageMesh')
    mesh.from_pydata(profile['points'], [], profile['faces'])
    mesh.update()
    obj = bpy.data.objects.new(profile['profile_id'] + '.Cage', mesh)
    collection.objects.link(obj)
    obj.display_type = 'WIRE'; obj.hide_render = True; obj.show_in_front = True
    obj['geometry_cage_profile'] = json.dumps(profile, ensure_ascii=False)
    for name in sorted(set(profile['regions'])):
        group = obj.vertex_groups.new(name=name)
        group.add([i for i, r in enumerate(profile['regions']) if r == name], 1., 'REPLACE')
    flagged = profile.get('metadata', {}).get('fit_report', {}).get('field_diagnostics', {}).get('review_control_indices', [])
    if flagged:
        obj.vertex_groups.new(name='Review_LocalDistortion').add(flagged, 1., 'REPLACE')
    attr = mesh.attributes.new('cage_point_id', 'INT', 'POINT')
    attr.data.foreach_set('value', np.arange(len(mesh.vertices), dtype=np.int32))
    return obj


def read_profile_object(obj):
    mesh_only(obj)
    if 'geometry_cage_profile' not in obj:
        raise ValueError('Choose a maintained geometry cage object')
    original = profiles.validate(json.loads(obj['geometry_cage_profile']))
    attr = obj.data.attributes.get('cage_point_id')
    ids = np.array([item.value for item in attr.data]) if attr else np.array([])
    if not np.array_equal(ids, np.arange(len(original['points']))):
        raise ValueError('Cage point identity changed; rebuild correspondence explicitly')
    faces = [list(f.vertices) for f in obj.data.polygons]
    if faces != original['faces']:
        raise ValueError('Cage topology changed; position editing only')
    result = dict(original)
    result['points'] = [list(obj.matrix_world @ v.co) for v in obj.data.vertices]
    return profiles.validate(result)


def fit_copy(garment, source_cage, target_cage, *, method='AFFINE_MLS', neighbors=24,
             cache_path=None, source_body=None):
    """Create an evaluated static candidate. Originals/weights are untouched.

The candidate deliberately has no active armature or old shape keys: its world
geometry already includes the captured source state. It is not a rigged result.
UVs/materials and the evaluated mesh's data layers survive the copy.
"""
    mesh_only(garment)
    source = read_profile_object(source_cage)
    target = read_profile_object(target_cage)
    profiles.pair(source, target)
    if not np.isclose(source['unit_scale'], bpy.context.scene.unit_settings.scale_length):
        raise ValueError('Scene units differ from the cage profiles')
    reference = source.get('metadata', {}).get('reference_body', {})
    body_capture = capture(source_body) if source_body else None
    if reference.get('geometry_fingerprint'):
        if body_capture is None:
            raise ValueError('Select the source body captured by this cage profile')
        if body_capture['metadata']['geometry_fingerprint'] != reference['geometry_fingerprint']:
            raise ValueError('Source body pose, shape or world placement differs from the cage capture; use a matching profile or rebuild it')
    snapshot = capture(garment)
    points = snapshot['points']
    reused = False
    if cache_path and Path(cache_path).exists():
        binding = cage_field.load_binding(cache_path)
        expected = binding['header']
        reused = (expected['source_fingerprint'] == profiles.fingerprint(source)
                  and expected['point_fingerprint'] == profiles.array_digest(points)
                  and expected['method'] == method and expected['neighbors'] == neighbors
                  and expected.get('regularization') == cage_field.DEFAULT_REGULARIZATION
                  and expected.get('topology_neighbors') is True
                  and expected.get('ownership') == snapshot['regions'])
    if not reused:
        binding = cage_field.bind(points, source, method=method, neighbors=neighbors,
                                  point_regions=snapshot['regions'], topology_neighbors=True)
        if cache_path:
            cage_field.save_binding(binding, cache_path)
    fitted, report, linear = cage_field.evaluate(binding, source, target)
    report['binding_reused'] = reused
    report['source_capture'] = snapshot['metadata']
    report['status'] = 'STATIC_CANDIDATE_REVIEW_REQUIRED'
    if report['nonpositive_local_determinants']:
        raise ValueError(f"Cage field has {report['nonpositive_local_determinants']} nonpositive local transforms; review cages first")
    if report['ill_conditioned_local_transforms']:
        raise ValueError(f"Cage field has {report['ill_conditioned_local_transforms']} strongly compressed local transforms; review cages first")
    if body_capture is not None:
        closest, normals, _ = nearest_samples(points, body_capture)
        # Body semantic ownership is a diagnostic, not a per-vertex projection.
        ease = cage_field.measure_ease(points, closest, normals, snapshot['regions'])
        report['source_ease'] = ease['summary']
        if cache_path:
            np.savez_compressed(str(cache_path) + '.ease.npz', distance=ease['distance'],
                                signed_normal_gap=ease['signed_normal_gap'], tangential_offset=ease['tangential_offset'],
                                regions=np.asarray(ease['regions']))
    depsgraph = bpy.context.evaluated_depsgraph_get()
    evaluated = garment.evaluated_get(depsgraph)
    mesh = bpy.data.meshes.new_from_object(evaluated, preserve_all_data_layers=True, depsgraph=depsgraph)
    obj = garment.copy(); obj.data = mesh; obj.name = garment.name + '.CageFit'
    obj.parent = None; obj.modifiers.clear(); obj.matrix_world = Matrix.Identity(4)
    obj.animation_data_clear()
    # Capture world-space custom normals before changing coordinates. Local
    # affine transport is an approximation for a spatially varying field; retain
    # sharp boundaries and explicitly require final shading review.
    custom = None
    if mesh.has_custom_normals:
        normal_matrix = np.asarray(evaluated.matrix_world.to_3x3().inverted().transposed())
        custom = np.array([normal_matrix @ np.array(n.vector) for n in mesh.corner_normals])
        vertex_ids = np.array([loop.vertex_index for loop in mesh.loops])
        inverse_transpose = np.linalg.inv(linear).transpose(0, 2, 1)
        custom = np.einsum('vi,vij->vj', custom, inverse_transpose[vertex_ids])
        custom /= np.maximum(np.linalg.norm(custom, axis=1), 1e-15)[:, None]
    mesh.vertices.foreach_set('co', fitted.astype(np.float32).ravel())
    mesh.update()
    if custom is not None:
        mesh.normals_split_custom_set(custom.tolist())
    bpy.context.scene.collection.objects.link(obj)
    report['custom_normals'] = 'Local affine transport; inspect shading' if custom is not None else 'Geometry normals'
    obj['geometry_cage_fit_report'] = json.dumps(report, ensure_ascii=False)
    return obj, report
