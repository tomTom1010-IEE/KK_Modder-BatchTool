"""Explicit flat-foot baseline preparation on copies, independent of bone rules.

Heel-key names are supplied by the caller after asset inspection. Do not infer
heel rest states from shoe names or force a diagonal ankle bone to horizontal.
"""
import json
import bpy
import numpy as np
from mathutils import Matrix
from . import cage_blender as engine, cage_refine


def shape_copy(obj, values, *, collection=None, suffix='.FlatReference'):
    engine.mesh_only(obj)
    keys = obj.data.shape_keys
    if values and (keys is None or any(name not in keys.key_blocks for name in values)):
        raise ValueError('Baseline shape-key names must exist on the selected asset')
    copy = obj.copy(); copy.data = obj.data.copy(); copy.name = obj.name + suffix
    (collection or bpy.context.scene.collection).objects.link(copy)
    if copy.data.shape_keys:
        copy.data.shape_keys.animation_data_clear()
        for name, value in values.items():
            copy.data.shape_keys.key_blocks[name].value = value
    copy['flat_baseline_changes'] = json.dumps(values)
    copy.hide_set(False)
    bpy.context.view_layer.update()
    return copy


def static_copy(obj, points=None, *, collection=None, suffix='.Static', report=None):
    """Bake evaluated world geometry; retain UV/material/corner-normal data.

The source rig and shape keys remain on the original. The result intentionally
has no modifier or parent: it is a geometry reference for later skinning work.
"""
    engine.mesh_only(obj)
    graph = bpy.context.evaluated_depsgraph_get()
    evaluated = obj.evaluated_get(graph)
    mesh = bpy.data.meshes.new_from_object(evaluated, preserve_all_data_layers=True, depsgraph=graph)
    before = np.array([evaluated.matrix_world @ v.co for v in mesh.vertices], dtype=float)
    after = before if points is None else np.asarray(points, float)
    if after.shape != before.shape or not np.isfinite(after).all():
        bpy.data.meshes.remove(mesh)
        raise ValueError('Static output must retain finite source vertex correspondence')
    faces = [list(p.vertices) for p in mesh.polygons]
    custom = None
    if mesh.has_custom_normals:
        world_normal = np.asarray(evaluated.matrix_world.to_3x3().inverted().transposed())
        custom = np.array([world_normal @ np.array(n.vector) for n in mesh.corner_normals])
        linear = cage_refine.mesh_linear_maps(before, after, faces)
        inverse_transpose = np.linalg.pinv(linear).transpose(0, 2, 1)
        ids = np.array([loop.vertex_index for loop in mesh.loops])
        custom = np.einsum('vi,vij->vj', custom, inverse_transpose[ids])
        custom /= np.maximum(np.linalg.norm(custom, axis=1), 1e-15)[:, None]
    copy = obj.copy(); copy.data = mesh; copy.name = obj.name + suffix
    copy.parent = None; copy.modifiers.clear(); copy.animation_data_clear()
    copy.matrix_world = Matrix.Identity(4)
    mesh.vertices.foreach_set('co', after.astype(np.float32).ravel()); mesh.update()
    if custom is not None:
        mesh.normals_split_custom_set(custom.tolist())
    (collection or bpy.context.scene.collection).objects.link(copy)
    copy.hide_set(False)
    copy['geometry_static_source'] = obj.name
    copy['geometry_static_report'] = json.dumps(report or {}, ensure_ascii=False)
    return copy
