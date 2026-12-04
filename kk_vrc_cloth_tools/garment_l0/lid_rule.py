# Moved for the G1 solidification from D:/Program/Neon Vertex/Garment-Transfer-Tests/kk-reference-20261016/scripts/lid_rule.py
# (SHA-256 d9ac986c4aa5725c9cbc5244ee31d33b5ae4555bc9a2cd691805d7c9d7c69803). Definitions below are verbatim; only this header changed.
# Not moved: research path setup (cache site directories, T), frozen_modules (frozen-snapshot loader), __main__ scan.
"""Authored lid rule (doc 16, part A). Source geometry only.

A source triangle is a lid triangle when
  (1) its longest edge is >= 40 mm,
  (2) its centroid lies inside the Shinano source body: frozen garment_shape_contact.Surface.query signed gap < 0,
  (3) it belongs to an edge-connected group of >= 3 triangles that satisfy (1) and (2).
Lid-only vertices are vertices referenced only by lid triangles. Every lid triangle must be a 3-vertex polygon of the
part's faces.json, so dropping the lid polygons and dropping the lid triangles describe the same solving mesh.

Run as a script: scans the processed parts of the round-15 jobs (MonoAkademia and Venomous in the confirmed configurations)
and writes dev-packages/lid-masks.json, the reference values for the remote implementation check. With an argument, writes
to that path instead (the remote check must not overwrite the reference file)."""
import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components

MIN_EDGE = 0.040
MIN_GROUP = 3


def lid_mask(points, triangles, source_surface):
    points = np.asarray(points, float); triangles = np.asarray(triangles, np.int64)
    corners = points[triangles]
    longest = np.linalg.norm(corners[:, [1, 2, 0]] - corners, axis=2).max(1)
    flag = np.zeros(len(triangles), bool)
    big = np.flatnonzero(longest >= MIN_EDGE)
    if len(big) == 0:
        return flag
    cand = big[source_surface.query(corners[big].mean(1))[3] < 0]
    if len(cand) == 0:
        return flag
    tri = triangles[cand]; nv = len(points)
    edges = np.sort(np.concatenate([tri[:, [0, 1]], tri[:, [1, 2]], tri[:, [2, 0]]]), 1)
    _, edge_id = np.unique(edges[:, 0] * nv + edges[:, 1], return_inverse=True)
    incidence = coo_matrix((np.ones(3 * len(tri)), (np.tile(np.arange(len(tri)), 3), edge_id)),
                           shape=(len(tri), edge_id.max() + 1)).tocsr()
    _, label = connected_components(incidence @ incidence.T, directed=False)
    flag[cand[np.bincount(label)[label] >= MIN_GROUP]] = True
    return flag


def lid_only_vertices(triangles, mask):
    kept = np.zeros(int(np.asarray(triangles).max()) + 1, bool); kept[np.asarray(triangles)[~mask].ravel()] = True
    return np.array([v for v in np.unique(np.asarray(triangles)[mask]) if not kept[v]], dtype=np.int64)


def lid_polygons(faces, triangles, mask):
    """Polygon indices of faces.json to drop. Each lid triangle must equal one 3-vertex polygon."""
    by_set = {}
    for i, f in enumerate(faces):
        if len(f) == 3:
            by_set.setdefault(tuple(sorted(int(v) for v in f)), []).append(i)
    out = []
    for t in np.asarray(triangles)[mask]:
        hit = by_set.get(tuple(sorted(int(v) for v in t)), [])
        if len(hit) != 1:
            raise ValueError(f'lid triangle {t.tolist()} does not map to exactly one 3-vertex polygon ({len(hit)})')
        out.append(hit[0])
    if len(set(out)) != len(out):
        raise ValueError('two lid triangles map to the same polygon')
    return sorted(out)


def reattach(solved, initial, triangles, mask):
    """Lid-only vertex = its initial position + the mean displacement (solved - initial) of the vertices that share a lid
    triangle with it and are not lid-only themselves."""
    x = np.array(solved, float, copy=True); only = set(int(v) for v in lid_only_vertices(triangles, mask))
    for v in sorted(only):
        nb = {int(w) for t in np.asarray(triangles)[mask] if v in t for w in t if int(w) not in only}
        if not nb:
            raise ValueError(f'lid-only vertex {v} has no kept neighbour')
        nb = sorted(nb); x[v] = initial[v] + np.mean(np.asarray(solved)[nb] - np.asarray(initial)[nb], axis=0)
    return x
