# Moved for the G1 solidification from D:/Program/Neon Vertex/Garment-Transfer-Tests/kk-reference-20261016/scripts/lid_rule2.py
# (SHA-256 664d37615932d9ab5429363bba5f7f14e8c20cac29d8172061dd9832f145b856). Definitions below are verbatim; only this header changed.
# Not moved: research path setup, SC_CASES and KK_JOBS (research scan lists), __main__ scan.
"""Authored lid rule, revision 2 (doc 20). Source geometry only.

Revision 1 (lid_rule.py, docs 16-19): a source triangle is a lid triangle when
  (1) its longest edge is >= 40 mm,
  (2) its centroid lies inside the source body (frozen garment_shape_contact.Surface.query signed gap < 0),
  (3) it belongs to an edge-connected group of >= 3 triangles that satisfy (1) and (2).
Revision 2 adds one condition on the group:
  (4) at least one triangle of the group has its centroid deeper than 10 mm inside the source body
      (signed gap < -0.010 m).
The groups are the edge-connected components of the triangles that satisfy (1) and (2), computed exactly as in
revision 1, so the revision-2 mask is always a subset of the revision-1 mask. lid_rule.py is unchanged. Lid-only vertices
(lid_rule.lid_only_vertices), the solving copies (lid_faces.solver_faces) and the reattachment (lid_faces.reattach_rings)
are used as before, with the revision-2 mask.

Run as a script: scans the processed and auxiliary parts of
  - the five KK dev outfits: the round-15 jobs of lid_rule.py (confirmed configurations), Shinano source body;
  - the fourteen S<->C cases: the dev1 jobs of sc_lid_scan_s1.py, each job's bundle source_body;
and writes, per part, the revision-1 and revision-2 lid triangle counts and, per revision-1 group, its size and centroid
depths. Every computed part is also checked against lid_rule.lid_mask (revision 1 recomputed from the groups must be
identical). Parts whose source file is not on this machine are marked 'source not available here'.

Usage: python -I lid_rule2.py OUTPUT_JSON"""
from . import lid_rule
import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components

MIN_DEPTH = 0.010


def lid_groups(points, triangles, source_surface):
    """Triangles that satisfy conditions (1) and (2), their edge-connected group label and their centroid signed gap (m).
    Same computation as lid_rule.lid_mask."""
    points = np.asarray(points, float); triangles = np.asarray(triangles, np.int64)
    empty = (np.zeros(0, np.int64), np.zeros(0, np.int64), np.zeros(0))
    corners = points[triangles]
    longest = np.linalg.norm(corners[:, [1, 2, 0]] - corners, axis=2).max(1)
    big = np.flatnonzero(longest >= lid_rule.MIN_EDGE)
    if len(big) == 0:
        return empty
    gap = np.asarray(source_surface.query(corners[big].mean(1))[3], float)
    inside = gap < 0
    cand = big[inside]; gap = gap[inside]
    if len(cand) == 0:
        return empty
    tri = triangles[cand]; nv = len(points)
    edges = np.sort(np.concatenate([tri[:, [0, 1]], tri[:, [1, 2]], tri[:, [2, 0]]]), 1)
    _, edge_id = np.unique(edges[:, 0] * nv + edges[:, 1], return_inverse=True)
    incidence = coo_matrix((np.ones(3 * len(tri)), (np.tile(np.arange(len(tri)), 3), edge_id)),
                           shape=(len(tri), edge_id.max() + 1)).tocsr()
    _, label = connected_components(incidence @ incidence.T, directed=False)
    return cand, np.asarray(label, np.int64), gap


def masks_from_groups(n_triangles, cand, label, gap, min_depth=MIN_DEPTH):
    """(revision-1 mask, revision-2 mask) from lid_groups output."""
    rev1 = np.zeros(n_triangles, bool); rev2 = np.zeros(n_triangles, bool)
    if len(cand) == 0:
        return rev1, rev2
    size = np.bincount(label)
    deepest = np.full(len(size), np.inf); np.minimum.at(deepest, label, gap)
    in_group = size[label] >= lid_rule.MIN_GROUP
    rev1[cand[in_group]] = True
    rev2[cand[in_group & (deepest[label] < -min_depth)]] = True
    return rev1, rev2


def lid_mask(points, triangles, source_surface, min_depth=MIN_DEPTH):
    """Revision-2 lid triangle mask (conditions 1-4)."""
    cand, label, gap = lid_groups(points, triangles, source_surface)
    return masks_from_groups(len(np.asarray(triangles)), cand, label, gap, min_depth)[1]


def scan_part(points, triangles, source_surface):
    """Row for one part: revision-1 and revision-2 counts, groups, and the revision-1 regression against lid_rule.lid_mask."""
    cand, label, gap = lid_groups(points, triangles, source_surface)
    rev1, rev2 = masks_from_groups(len(triangles), cand, label, gap)
    reference = lid_rule.lid_mask(points, triangles, source_surface)
    if not np.array_equal(rev1, reference):
        raise RuntimeError('revision 1 recomputed from the groups differs from lid_rule.lid_mask')
    groups = []
    if len(cand):
        for g in range(int(label.max()) + 1):
            sel = label == g
            if sel.sum() < lid_rule.MIN_GROUP:
                continue
            groups.append({'triangles': int(sel.sum()), 'first_triangle': int(cand[sel].min()),
                           'deepest_centroid_mm': round(float(gap[sel].min()) * 1000, 4),
                           'median_centroid_mm': round(float(np.median(gap[sel])) * 1000, 4),
                           'revision2': bool(gap[sel].min() < -MIN_DEPTH)})
        groups.sort(key=lambda r: r['first_triangle'])
    size = np.bincount(label) if len(cand) else np.zeros(0, np.int64)
    row = {'computed': True, 'triangles': int(len(triangles)), 'rev1_lid_triangles': int(rev1.sum()),
           'rev2_lid_triangles': int(rev2.sum()), 'rev1_equals_lid_rule': True, 'groups': groups,
           'candidates_outside_groups': int((size[label] < lid_rule.MIN_GROUP).sum()) if len(cand) else 0}
    if rev2.any():
        row.update(rev2_lid_triangle_indices=np.flatnonzero(rev2).tolist(),
                   rev2_lid_only_vertices=lid_rule.lid_only_vertices(triangles, rev2).tolist())
    return row
