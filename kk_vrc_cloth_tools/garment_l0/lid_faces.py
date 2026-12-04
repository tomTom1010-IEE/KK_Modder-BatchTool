# Moved for the G1 solidification from D:/Program/Neon Vertex/Garment-Transfer-Tests/kk-reference-20261016/scripts/lid_faces.py
# (SHA-256 a472da77877e7d12aaba2bb59c4b51b8bec513dcbbb5d4442798793029d145b4). Definitions below are verbatim; only this header changed.
# Not moved: research path setup.
"""Doc 18 supplement 1: solving faces and reattachment for lid triangles that lie inside non-triangle polygons.

The lid rule is unchanged (lid_rule.lid_mask). This module replaces two helpers of lid_rule.py for the solving copies:
  - lid_rule.lid_polygons required every lid triangle to be a 3-vertex polygon of faces.json;
  - lid_rule.reattach required every lid-only vertex to share a lid triangle with a kept vertex.
Whenever those helpers do not raise, the replacements give the same result (solver_faces drops exactly the polygons that
lid_polygons returns; reattach_rings calls lid_rule.reattach).

Triangle-polygon correspondence: a part's .npz triangles list the faces.json polygons in order, len(face) - 2 triangles per
polygon (Blender loop-triangle order), with the polygon's winding. triangle_owner checks this (count, membership, winding)
and raises ValueError otherwise.

Solving faces (solver_faces): a polygon whose triangles are all lid triangles is dropped; a polygon with some lid triangles
is replaced, at its position, by its remaining triangles as 3-vertex polygons in .npz vertex order; every other polygon is
kept unchanged. The solving .npz drops the lid triangles and keeps the order of the rest. The two copies then describe the
same mesh; solver_faces checks this with triangle_owner on the copy.

Reattachment (reattach_rings): ring 1 = lid-only vertices that share a lid triangle with a vertex that is not lid-only;
ring k > 1 = remaining lid-only vertices that share a lid triangle with a ring k - 1 vertex. Ring 1 is placed exactly as
lid_rule.reattach (initial + mean displacement of those neighbours). Ring k > 1: initial + mean displacement
(placed - initial) of its ring k - 1 neighbours. Lid-only vertices that no ring reaches (islands made only of lid
triangles; ring 0) keep their initial position."""
from . import lid_rule
import numpy as np

def triangle_owner(faces, triangles):
    """Polygon index of each .npz triangle; raises ValueError if the triangles are not the polygons' triangles in order."""
    triangles = np.asarray(triangles, np.int64)
    sizes = np.array([len(f) for f in faces], np.int64)
    if len(faces) == 0 or (sizes < 3).any():
        raise ValueError('faces.json is empty or has a polygon with fewer than 3 vertices')
    if int((sizes - 2).sum()) != len(triangles):
        raise ValueError(f'{len(triangles)} triangles, but the polygons give {int((sizes - 2).sum())}')
    offset = np.concatenate([[0], np.cumsum(sizes - 2)])
    for i, face in enumerate(faces):
        n = len(face); pos = {int(v): k for k, v in enumerate(face)}
        if len(pos) != n:
            raise ValueError(f'polygon {i} repeats a vertex: {list(face)}')
        for t in range(offset[i], offset[i + 1]):
            tri = [int(v) for v in triangles[t]]
            if any(v not in pos for v in tri):
                raise ValueError(f'triangle {t} {tri} is not inside polygon {i} {list(face)}')
            a, b, c = (pos[v] for v in tri)
            if not (b - a) % n < (c - a) % n:
                raise ValueError(f'triangle {t} {tri} has the opposite winding of polygon {i} {list(face)}')
    return np.repeat(np.arange(len(faces)), sizes - 2)


def solver_faces(faces, triangles, mask):
    """faces.json polygons for the solving copy, and a report of the removed and split polygons."""
    triangles = np.asarray(triangles, np.int64); mask = np.asarray(mask, bool)
    owner = triangle_owner(faces, triangles)
    sizes = np.array([len(f) - 2 for f in faces], np.int64)
    offset = np.concatenate([[0], np.cumsum(sizes)])
    lids = np.bincount(owner[mask], minlength=len(faces))
    out, removed, split = [], [], []
    for i, face in enumerate(faces):
        if lids[i] == 0:
            out.append(face)
        elif lids[i] == sizes[i]:
            removed.append(i)
        else:
            ids = range(int(offset[i]), int(offset[i + 1]))
            kept = [t for t in ids if not mask[t]]
            out.extend([int(v) for v in triangles[t]] for t in kept)
            split.append({'polygon': i, 'vertices': [int(v) for v in face], 'lid_triangles': [t for t in ids if mask[t]],
                          'kept_triangles': kept, 'kept_as': [[int(v) for v in triangles[t]] for t in kept]})
    triangle_owner(out, triangles[~mask])      # the solving faces and the solving .npz describe the same mesh
    return out, {'polygons_before': len(faces), 'polygons_after': len(out), 'removed_polygons': removed,
                 'split_polygons': split}


def lid_only_rings(triangles, mask):
    """{lid-only vertex: ring}; ring 0 = not reached from any vertex that is not lid-only."""
    tri = np.asarray(triangles)[np.asarray(mask, bool)]
    only = set(int(v) for v in lid_rule.lid_only_vertices(triangles, mask))
    nbrs = {v: set() for v in only}
    for t in tri:
        t = [int(v) for v in t]
        for v in t:
            if v in only:
                nbrs[v].update(w for w in t if w != v)
    ring, k = {}, 0
    while True:
        k += 1
        new = [v for v in sorted(only) if v not in ring and any(w not in only or w in ring for w in nbrs[v])]
        if not new:
            break
        for v in new:
            ring[v] = k
    return {v: ring.get(v, 0) for v in sorted(only)}


def reattach_rings(solved, initial, triangles, mask):
    rings = lid_only_rings(triangles, mask)
    if all(r == 1 for r in rings.values()):
        return lid_rule.reattach(solved, initial, triangles, mask)
    x = np.array(solved, float, copy=True); S = np.asarray(solved); I = np.asarray(initial)
    tri = np.asarray(triangles)[np.asarray(mask, bool)]
    for k in range(1, max(rings.values()) + 1):
        for v in [v for v, r in rings.items() if r == k]:
            if k == 1:
                nb = sorted({int(w) for t in tri if v in t for w in t if int(w) not in rings})
                x[v] = initial[v] + np.mean(S[nb] - I[nb], axis=0)
            else:
                nb = sorted({int(w) for t in tri if v in t for w in t if rings.get(int(w)) == k - 1})
                x[v] = initial[v] + np.mean(x[nb] - I[nb], axis=0)
    for v, r in rings.items():
        if r == 0:
            x[v] = initial[v]
    return x
