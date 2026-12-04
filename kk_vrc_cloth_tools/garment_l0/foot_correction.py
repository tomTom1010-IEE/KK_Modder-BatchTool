# Moved for the G1 solidification from D:/Program/Neon Vertex/Garment-Transfer-Tests/kk-reference-20261016/doc30-local/foot_correction.py
# (SHA-256 8f09a49b2387853193272b6eb5ff2817ff50a7d330cdd23f5d984f148b202554). Definitions below are verbatim; only this header changed.
# Not moved: research path setup (import lid_rule for the cache site directories), _outfits and __main__ (the doc 30 thirteen-outfit check driver).
"""Doc 30 reference implementation: F1a-foot, an additive foot correction applied after the frozen F1a prealignment.

  F1a-foot(v) = F1a(v) + delta(v)   for the processed parts that reach the forefoot; F1a(v) for every other part
  delta(v)    = sum over feet s of g(w_s(v)) * [T'_s(v) - T_s(v)],   g(w) = max(0, w - EPS) / (1 - EPS),  EPS = 0.01

- w_s: the FOOT_<s> weight of the frozen cage_prealign.deform (rational capsule weight r^2 / (d^2 + r^2)^2,
  normalized over all segments), recomputed here with the same operations;
- T_s: the frozen FOOT_<s> affine (linear, translation); T'_s: T_s composed with a correction expressed in the
  source foot frame (rows: foot axis ANKLE->TOE, lateral = axis x up, vertical = lateral x axis), origin at the source
  ankle. x = axial coordinate:
    A: for x > 0 the axial coordinate is multiplied by (t_tip / s_tip) / axial_scale_frozen, where s_tip, t_tip are the
       distances from each body's ankle to its farthest foot vertex along its own foot axis (body geometry, not the TOE
       landmark); x <= 0 unchanged;
  and, as an alternative to T_s altogether,
    C: T'_s = the affine map of four anatomical points of the two flat feet, source -> target: ankle (frozen ANKLE
       landmark), toe tip (farthest foot vertex along the frozen foot axis), heel (rearmost vertex among the lowest 30 %
       of the foot), lateral ball (largest |x| vertex at 60-80 % of ankle->tip). It aligns the foot length, the pitch
       of the foot (ankle angle) and the ankle height above the sole with the real geometry. Applied with a ramp
       r(v) = clip(-(z_v - z_ankle,source) / 20 mm, 0, 1): nothing at or above the source ankle height moves.
  Foot vertices of a body: region LEG_<s>, below the ankle landmark + 10 mm (doc 29).
- delta is exactly 0.0 where every g = 0 (w_s <= EPS), so F1a-foot equals F1a bitwise there.

Part gates (source geometry, flat Shinano foot; resolution independent):
  reaches the forefoot (correction applied): the part lies within 15 mm of >= 25 % of the source forefoot vertices
      (axial coordinate > 0.5 s_tip) of either foot;
  covers the toes (doc 30 criterion 1 applies): reaches the forefoot, lies within 15 mm of >= 90 % of the toe-region
      vertices (axial coordinate > 0.85 s_tip), and <= 5 % of that foot's vertices lie outside the part (closest point
      within 30 mm, signed distance along the face normal >= 0).
Parts authored for high heels (author heel keys Toe_heels / Toe_highheels on the body) do not sit on the flat source
foot; they fail the reach gate and are not corrected here (doc 30: the heel -> flat ankle alignment needs the
heel-posed Shinano body).

Usage: python -I foot_correction.py OUT_DIR   (computes the gates and the A/C deltas for the 13 KK outfits of doc 30;
writes foot-correction-check.json and foot-correction-check.npz)."""
import numpy as np
from scipy.spatial import cKDTree

EPS = 0.01
FORE_FRACTION, TOE_FRACTION, NEAR = 0.5, 0.85, 0.015
REACH_COVERAGE, TOE_COVERAGE, COVER_OUTSIDE_MAX = 0.25, 0.90, 0.05


def _frame(axis):
    up = np.array([0, 0, 1.0]); lat = np.cross(axis, up); lat /= np.linalg.norm(lat)
    return np.vstack([axis, lat, np.cross(lat, axis)])


class FootCorrection:
    def __init__(self, bundle):
        self.model = bundle['prealign']; self.bones = self.model['bones']
        self.names = [b['name'] for b in self.bones]
        self.SB, self.TB = bundle['source_body'], bundle['target_body']
        self.feet = {s: self._geometry(s) for s in ('L', 'R')}
        heads = np.array([b['source_head'] for b in self.bones]); tails = np.array([b['source_tail'] for b in self.bones])
        self._heads, self._axis = heads, tails - heads
        self._length2 = np.sum(self._axis * self._axis, axis=1)
        self._radii2 = np.array([b['radius'] ** 2 for b in self.bones])

    @staticmethod
    def foot_vertices(body, side, head):
        P = np.asarray(body['points'], float); reg = np.asarray(body['regions']).astype(str)
        return P[(reg == f'LEG_{side}') & (P[:, 2] < head[2] + 0.010)]

    def _geometry(self, side):
        b = self.bones[self.names.index(f'FOOT_{side}')]
        sh, st, th, tt = (np.array(b[k], float) for k in ('source_head', 'source_tail', 'target_head', 'target_tail'))
        sa = (st - sh) / np.linalg.norm(st - sh); ta = (tt - th) / np.linalg.norm(tt - th)
        sf, tf = _frame(sa), _frame(ta)
        SQ, TQ = self.foot_vertices(self.SB, side, sh), self.foot_vertices(self.TB, side, th)
        s_tip, t_tip = float(((SQ - sh) @ sa).max()), float(((TQ - th) @ ta).max())

        def vext(Q, head, fr, tip):
            loc = (Q - head) @ fr.T
            m = (loc[:, 0] > .65 * tip) & (loc[:, 0] < .95 * tip)
            lo, hi = np.quantile(loc[m, 2], [.1, .9]); return hi - lo
        v_ratio = vext(TQ, th, tf, t_tip) / vext(SQ, sh, sf, s_tip)
        anat_s, anat_t = self._anatomical(SQ, sh, sa, s_tip), self._anatomical(TQ, th, ta, t_tip)
        M = np.linalg.solve(np.c_[anat_s, np.ones(4)], anat_t)  # [p 1] @ M = anatomical map (4 x 3)
        return dict(index=self.names.index(f'FOOT_{side}'), L=np.array(b['linear'], float), t=np.array(b['translation'], float),
                    anat_source=anat_s, anat_target=anat_t, anat_M=M, z_ankle=float(sh[2]),
                    sh=sh, sa=sa, sf=sf, SQ=SQ, tree=cKDTree(SQ), s_tip=s_tip, t_tip=t_tip, v_ratio=float(v_ratio),
                    axial_frozen=float(b['axial_scale']), vertical_frozen=float(b['transverse_scales'][1]))

    @staticmethod
    def _anatomical(Q, head, axis, tip):
        x = (Q - head) @ axis
        toe = Q[np.argmax(x)]
        low = Q[Q[:, 2] < np.quantile(Q[:, 2], 0.30)]
        heel = low[np.argmin((low - head) @ axis)]
        band = Q[(x > .6 * tip) & (x < .8 * tip)]
        ball = band[np.argmax(np.abs(band[:, 0]))]
        return np.vstack([head, toe, heel, ball])

    def weights(self, p):
        """Normalized segment weights of the frozen cage_prealign.deform (same operations)."""
        delta = p[:, None, :] - self._heads
        t = np.clip(np.einsum('vsi,si->vs', delta, self._axis) / self._length2, 0., 1.)
        distance2 = np.sum((delta - t[:, :, None] * self._axis) ** 2, axis=2)
        w = self._radii2 / (distance2 + self._radii2) ** 2
        return w / w.sum(axis=1, keepdims=True)

    def _map(self, p, side, variant):
        """Variant A: T'_s(p) - T_s(p) with the forefoot axial rescale in the source foot frame."""
        if variant != 'A':
            raise ValueError(variant)
        G = self.feet[side]
        loc = (p - G['sh']) @ G['sf'].T
        x = loc[:, 0]
        new = loc.copy()
        new[:, 0] = np.where(x > 0, x * ((G['t_tip'] / G['s_tip']) / G['axial_frozen']), x)
        q = G['sh'] + new @ G['sf']
        return (q @ G['L'] + G['t']) - (p @ G['L'] + G['t'])

    def delta(self, source_points, variant, eps=EPS):
        p = np.asarray(source_points, float)
        w = self.weights(p); out = np.zeros_like(p)
        for side, G in self.feet.items():
            g = np.clip(w[:, G['index']] - eps, 0, None) / (1 - eps)
            if variant == 'C':
                ramp = np.clip(-(p[:, 2] - G['z_ankle']) / 0.020, 0, 1)
                d = (np.c_[p, np.ones(len(p))] @ G['anat_M']) - (p @ G['L'] + G['t'])
                out += (g * ramp)[:, None] * d
            else:
                out += g[:, None] * self._map(p, side, variant)
        return out

    def coverage(self, source_points, triangles):
        """Per foot: fraction of the source forefoot / toe-region vertices within 15 mm of the part, and the fraction
        of all source foot vertices outside the part (closest point within 30 mm, signed distance >= 0)."""
        import trimesh
        mesh = trimesh.Trimesh(np.asarray(source_points, float), np.asarray(triangles), process=False, validate=False)
        res = {}
        for side, G in self.feet.items():
            x = (G['SQ'] - G['sh']) @ G['sa']
            cl, dist, tid = trimesh.proximity.closest_point(mesh, G['SQ'])
            sg = np.einsum('ij,ij->i', G['SQ'] - cl, mesh.face_normals[tid])
            fore, toe = x > FORE_FRACTION * G['s_tip'], x > TOE_FRACTION * G['s_tip']
            res[side] = {'forefoot_covered': float((dist[fore] <= NEAR).mean()),
                         'toe_region_covered': float((dist[toe] <= NEAR).mean()),
                         'foot_outside': float(((sg >= 0) & (dist <= 0.030)).mean())}
        return res


def classify_and_delta(fc, parts):
    """parts: {name: (points, triangles)} in source space. Returns the record and the A/C deltas of reaching parts."""
    rec, deltas = {}, {}
    for name, (P, T) in parts.items():
        cov = fc.coverage(P, T)
        reaching = any(c['forefoot_covered'] >= REACH_COVERAGE for c in cov.values())
        r = {'vertices': int(len(P)), 'coverage': cov, 'reaches_forefoot': reaching,
             'covers_toes': any(c['forefoot_covered'] >= REACH_COVERAGE and c['toe_region_covered'] >= TOE_COVERAGE
                                and c['foot_outside'] <= COVER_OUTSIDE_MAX for c in cov.values())}
        if reaching:
            for v in ('A', 'C'):
                d = fc.delta(P, v); n = np.linalg.norm(d, axis=1)
                deltas[f'{name}::{v}'] = d
                r[v] = {'moved_vertices': int((n > 0).sum()), 'max_delta_mm': round(float(n.max()) * 1000, 3)}
        rec[name] = r
    return rec, deltas
