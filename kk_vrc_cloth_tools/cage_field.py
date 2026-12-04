"""Reusable geometry-only cage bindings and source ease measurements (NumPy).

The affine MLS backend fits local linear maps around fixed source neighborhoods.
The displacement backend is a deliberately simpler comparison. Neither is a
collision certificate or a skinning-weight transfer. No automatic hard-edge or
wrinkle recognition is performed; all original vertices follow the same field.
"""
import json
import heapq
from pathlib import Path

import numpy as np

from . import cage_profiles as profiles

DEFAULT_REGULARIZATION = 0.03
BINDING_VERSION = 1


def _points(value, label):
    value = np.asarray(value, dtype=float)
    if value.ndim != 2 or value.shape[1] != 3 or not np.isfinite(value).all():
        raise ValueError(f"{label} must be finite N x 3 coordinates")
    return value


def _global_linear(source, target):
    a = source - source.mean(0)
    b = target - target.mean(0)
    # Fill unconstrained directions with identity. This also preserves identity
    # for planar source controls, unlike a bare pseudoinverse of positions.
    return np.eye(3) + np.linalg.pinv(a, rcond=1e-10) @ (b - a)


def _graph_neighborhoods(points, faces, count):
    adjacency = [dict() for _ in points]
    for face in faces:
        for a, b in zip(face, face[1:] + face[:1]):
            distance = float(np.linalg.norm(points[a] - points[b]))
            adjacency[a][b] = distance; adjacency[b][a] = distance
    neighborhoods = []
    for seed in range(len(points)):
        queue = [(0., seed)]; visited = set(); row = []
        while queue and len(row) < count:
            distance, current = heapq.heappop(queue)
            if current in visited:
                continue
            visited.add(current); row.append(current)
            for neighbor, edge_length in adjacency[current].items():
                if neighbor not in visited:
                    heapq.heappush(queue, (distance + edge_length, neighbor))
        neighborhoods.append(row)
    return neighborhoods


def bind(points, source_profile, *, point_regions=None, neighbors=24,
         method="AFFINE_MLS", regularization=DEFAULT_REGULARIZATION, chunk_size=256,
         topology_neighbors=False):
    """Cache source neighborhoods/moments once; reuse for target cage edits.

point_regions is an optional explicit geometric ownership mask, not six-budget
weights. None permits all controls. A row may name several admitted regions,
allowing deliberate transitions without admitting the opposite limb.
"""
    profiles.validate(source_profile)
    points = _points(points, "Query points")
    source = _points(source_profile["points"], "Cage")
    if not len(points):
        raise ValueError("No points to bind")
    if method not in {"AFFINE_MLS", "DISPLACEMENT", "HOTOOLS_DISPLACEMENT"}:
        raise ValueError("Unknown cage field backend")
    if not 4 <= int(neighbors) <= len(source):
        raise ValueError("Neighbors must be between four and the control count")
    if not np.isfinite(regularization) or regularization < 0:
        raise ValueError("Invalid MLS regularization")
    if point_regions is not None and len(point_regions) != len(points):
        raise ValueError("Geometry ownership length differs from query points")
    k = int(neighbors)
    indices = np.empty((len(points), k), dtype=np.int64)
    weights = np.empty((len(points), k), dtype=float)
    cage_regions = np.asarray(source_profile["regions"])
    graph = _graph_neighborhoods(source, source_profile['faces'], k) if topology_neighbors else None
    if topology_neighbors and not source_profile['faces']:
        raise ValueError('Topology neighborhoods require cage faces')
    for start in range(0, len(points), chunk_size):
        q = points[start:start + chunk_size]
        d2 = np.sum((q[:, None, :] - source[None, :, :]) ** 2, axis=2)
        if point_regions is not None:
            for row, admitted in enumerate(point_regions[start:start + len(q)]):
                if admitted is None:
                    continue
                if isinstance(admitted, str):
                    admitted = [admitted]
                mask = np.isin(cage_regions, admitted)
                if mask.sum() < (1 if graph is not None else k):
                    raise ValueError(f"Too few cage controls in admitted regions at vertex {start + row}")
                d2[row, ~mask] = np.inf
        if graph is not None:
            rows = [graph[seed] for seed in np.argmin(d2, axis=1)]
            if any(len(row) < 4 for row in rows):
                raise ValueError('A cage component has fewer than four controls; repair the proxy')
            near = np.array([row + [row[-1]] * (k - len(row)) for row in rows])
            unique = np.array([[i < len(row) for i in range(k)] for row in rows])
            distances = np.linalg.norm(source[near] - q[:, None, :], axis=2)
        else:
            near = np.argpartition(d2, k - 1, axis=1)[:, :k]
            distances = np.sqrt(np.take_along_axis(d2, near, axis=1))
            unique = np.ones_like(near, dtype=bool)
        # Positive support at the last neighbor prevents zero-weight degenerate
        # shells. Normalize all lengths: meter/cm imports give the same field.
        if method == 'HOTOOLS_DISPLACEMENT':
            ordered = np.sort(distances, axis=1)
            radius = np.maximum(ordered[:, -2:].mean(axis=1), 1e-12)
        else:
            radius = np.maximum(distances.max(1), 1e-12) * 1.05
        t = np.minimum(distances / radius[:, None], 1.)
        w = (1 - t) ** 4 * (4 * t + 1)
        w *= unique
        empty = w.sum(1) < 1e-30
        w[empty] = unique[empty].astype(float)
        w /= w.sum(1)[:, None]
        indices[start:start + len(q)] = near
        weights[start:start + len(q)] = w
    controls = source[indices]
    centers = np.einsum("vk,vkj->vj", weights, controls)
    delta = controls - centers[:, None, :]
    scale = np.sqrt(np.einsum("vk,vki,vki->v", weights, delta, delta))
    scale = np.maximum(scale, np.linalg.norm(np.ptp(source, axis=0)) * 1e-12)
    normalized = delta / scale[:, None, None]
    covariance = np.einsum("vk,vki,vkj->vij", weights, normalized, normalized)
    inverse = np.linalg.pinv(covariance + regularization * np.eye(3), rcond=1e-12)
    return {
        "header": {"version": BINDING_VERSION, "source_fingerprint": profiles.fingerprint(source_profile),
                   "point_fingerprint": profiles.array_digest(points), "method": method,
                   "neighbors": k, "regularization": float(regularization),
                   "topology_neighbors": bool(topology_neighbors),
                   "ownership": point_regions},
        "points": points.copy(), "indices": indices, "weights": weights,
        "centers": centers, "scale": scale, "normalized": normalized,
        "inverse": inverse, "rank": np.linalg.matrix_rank(covariance, tol=1e-8),
    }


def evaluate(binding, source_profile, target_profile):
    source, target = profiles.pair(source_profile, target_profile)
    if binding['header'].get('version') != BINDING_VERSION:
        raise ValueError('Unsupported cage binding version; rebuild the binding')
    if binding["header"]["source_fingerprint"] != profiles.fingerprint(source_profile):
        raise ValueError("Source cage changed; rebuild the binding")
    if binding["header"]["point_fingerprint"] != profiles.array_digest(binding["points"]):
        raise ValueError("Bound geometry changed; rebuild the binding")
    near = binding["indices"]
    w = binding["weights"]
    if near.shape != w.shape or near.min() < 0 or near.max() >= len(source):
        raise ValueError("Invalid binding control indices")
    target_center = np.einsum("vk,vkj->vj", w, target[near])
    points = binding["points"]
    if binding["header"]["method"] in {"DISPLACEMENT", "HOTOOLS_DISPLACEMENT"}:
        linear = np.repeat(np.eye(3)[None, :, :], len(points), axis=0)
        fitted = points + target_center - binding["centers"]
    else:
        target_delta = (target[near] - target_center[:, None, :]) / binding["scale"][:, None, None]
        rhs = np.einsum("vk,vki,vkj->vij", w, binding["normalized"], target_delta)
        ownership = binding['header'].get('ownership')
        if ownership is None:
            prior = _global_linear(source, target)
        else:
            prior = np.empty((len(points), 3, 3))
            labels = np.asarray(source_profile['regions'])
            memo = {}
            for row, admitted in enumerate(ownership):
                key = None if admitted is None else ((admitted,) if isinstance(admitted, str) else tuple(sorted(admitted)))
                if key not in memo:
                    mask = np.ones(len(source), bool) if key is None else np.isin(labels, key)
                    memo[key] = _global_linear(source[mask], target[mask])
                prior[row] = memo[key]
        rhs += binding["header"]["regularization"] * prior
        linear = binding["inverse"] @ rhs
        fitted = target_center + np.einsum("vi,vij->vj", points - binding["centers"], linear)
    if not np.isfinite(fitted).all():
        raise ValueError("Non-finite cage deformation")
    determinants = np.linalg.det(linear)
    singular = np.linalg.svd(linear, compute_uv=False)
    condition = singular[:, 0] / np.maximum(singular[:, -1], 1e-15)
    return fitted, {
        "vertices": len(points), "method": binding["header"]["method"],
        "rank_deficient_neighborhoods": int(np.sum(binding["rank"] < 3)),
        "nonpositive_local_determinants": int(np.sum(determinants <= 0)),
        "min_local_determinant": float(determinants.min()),
        "min_local_singular_value": float(singular[:, -1].min()),
        "max_local_condition_number": float(condition.max()),
        "ill_conditioned_local_transforms": int(np.sum(condition > 100)),
        "max_displacement": float(np.linalg.norm(fitted - points, axis=1).max()),
        "determinant_scope": ("Local affine fits, not the complete field Jacobian"
                              if binding['header']['method'] == 'AFFINE_MLS'
                              else "Identity offset transport; field folding is not tested"),
        "collision_certified": False,
    }, linear


def _region_family(region):
    """Continuous ownership within a torso or one hand/arm, with opposite-side exclusion."""
    if region in {'TORSO', 'CHEST_L', 'CHEST_R'}:
        return 'TORSO'
    if region.startswith(('ARM_', 'HAND_', 'DIGIT_')):
        return 'UPPER_' + region[-1]
    return region


def bind_graph(points, source_profile, regions, *, neighbors=24,
               node_topology=True, regularization=DEFAULT_REGULARIZATION):
    """Blend fixed local node transforms instead of switching a query's affine fit.

Each cage node has one transform fitted to a connected control neighborhood.
Query weights use normalized spatial Wendland supports inside compatible body
families. This removes the piecewise-constant nearest-seed neighborhood artifact;
it is still a discrete field, not a proof of global injectivity.
"""
    source = np.asarray(source_profile['points'],float)
    k = min(neighbors, len(source))
    local = bind(source, source_profile, point_regions=source_profile['regions'],
                 neighbors=k, topology_neighbors=node_topology, regularization=regularization)
    # Ownership belongs to geometry families, not the six skinning budgets.
    control_regions=sorted(set(source_profile['regions']))
    admitted={label:[r for r in control_regions if _region_family(r)==_region_family(label)]
              for label in set(regions)}
    query_regions = [admitted[label] for label in regions]
    binding = bind(points, source_profile, point_regions=query_regions, neighbors=k,
                   method='DISPLACEMENT', topology_neighbors=False)
    return {'nodes':local, 'queries':binding, 'regions':list(regions)}


def evaluate_graph(binding, source_profile, target_profile):
    source, target = profiles.pair(source_profile, target_profile)
    local, queries = binding['nodes'], binding['queries']
    _, node_report, node_linear = evaluate(local, source_profile, target_profile)
    # Run the shared cache/point validation even though only query weights are used.
    evaluate(queries, source_profile, target_profile)
    points=queries['points'];k=queries['header']['neighbors']
    regularization=local['header']['regularization']
    indices, weights = queries['indices'], queries['weights']
    maps = node_linear[indices]
    local_outputs = target[indices] + np.einsum('vki,vkij->vkj',
                                               np.asarray(points)[:, None, :] - source[indices], maps)
    fitted = np.einsum('vk,vki->vi', weights, local_outputs)
    linear = np.einsum('vk,vkij->vij', weights, maps)
    determinants = np.linalg.det(linear); singular = np.linalg.svd(linear, compute_uv=False)
    condition = singular[:, 0] / np.maximum(singular[:, -1], 1e-15)
    return fitted, {'method': 'SEMANTIC_DEFORMATION_GRAPH', 'vertices': len(points),
                    'neighbors':k, 'regularization':regularization,
                    'node_diagnostics': node_report,
                    'nonpositive_local_determinants':int(np.sum(determinants<=0)),
                    'ill_conditioned_local_transforms':int(np.sum(condition>100)),
                    'max_local_condition_number':float(condition.max()),
                    'determinant_scope':'Weighted local node maps, not full field Jacobian',
                    'collision_certified':False}, linear


def graph_deform(points, source_profile, target_profile, regions, *, neighbors=24,
                 node_topology=True, regularization=DEFAULT_REGULARIZATION):
    binding=bind_graph(points,source_profile,regions,neighbors=neighbors,
                       node_topology=node_topology,regularization=regularization)
    return evaluate_graph(binding,source_profile,target_profile)


def save_graph_binding(binding, path):
    """Two numeric NPZ bindings plus a small JSON manifest; never pickle data."""
    path=Path(path)
    save_binding(binding['nodes'],str(path)+'.nodes.npz')
    save_binding(binding['queries'],str(path)+'.queries.npz')
    path.write_text(json.dumps({'version':1,'regions':binding['regions']}),encoding='utf-8')


def load_graph_binding(path):
    path=Path(path);manifest=json.loads(path.read_text(encoding='utf-8'))
    if manifest.get('version')!=1:raise ValueError('Unknown graph binding version')
    return {'nodes':load_binding(str(path)+'.nodes.npz'),
            'queries':load_binding(str(path)+'.queries.npz'),'regions':manifest['regions']}


def save_binding(binding, path):
    """Numeric cache only; no pickle or executable data."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as stream:
        np.savez_compressed(stream, header=np.array(json.dumps(binding["header"])),
                            **{k: v for k, v in binding.items() if k != "header"})
    return path


def inspect_pair(source_profile, target_profile, *, neighbors=24):
    """Review samples at controls; not a global injectivity/collision proof."""
    binding = bind(source_profile['points'], source_profile,
                   point_regions=source_profile['regions'], topology_neighbors=True,
                   neighbors=min(neighbors, len(source_profile['points'])))
    output, report, linear = evaluate(binding, source_profile, target_profile)
    condition = np.linalg.cond(linear)
    needs_review = (np.linalg.det(linear) <= 0) | (condition > 100)
    report['review_control_indices'] = np.flatnonzero(needs_review).tolist()
    report['review_point_ids'] = [source_profile['point_ids'][i] for i in report['review_control_indices']]
    report['control_target_error_quantiles'] = np.quantile(
        np.linalg.norm(output - np.asarray(target_profile['points']), axis=1), [.5, .9, .99, 1.]).tolist()
    return report


def load_binding(path):
    with np.load(path, allow_pickle=False) as archive:
        binding = {k: archive[k].copy() for k in archive.files if k != "header"}
        binding["header"] = json.loads(str(archive["header"]))
    if binding["header"].get("version") != BINDING_VERSION:
        raise ValueError("Unsupported cage binding version")
    return binding


def measure_ease(points, surface_points, normals, regions):
    """Keep per-vertex observations AND regional statistics, without projection.

signed_normal_gap is a local nearest-surface measurement, not a global inside/
outside classification. Free hems retain these observations without being
constrained to reproduce each point's nearest-body distance.
"""
    p = _points(points, "Garment")
    q = _points(surface_points, "Body samples")
    n = _points(normals, "Body normals")
    if p.shape != q.shape or p.shape != n.shape or len(regions) != len(p):
        raise ValueError("Incompatible ease samples")
    lengths = np.linalg.norm(n, axis=1)
    if np.any(lengths < 1e-12):
        raise ValueError("Missing body sample normal")
    n = n / lengths[:, None]
    offset = p - q
    signed = np.einsum("vi,vi->v", offset, n)
    distance = np.linalg.norm(offset, axis=1)
    tangent = np.sqrt(np.maximum(0, distance ** 2 - signed ** 2))
    summary = {}
    for region in sorted(set(regions)):
        mask = np.asarray(regions) == region
        summary[region] = {"vertices": int(mask.sum()),
                           "distance_quantiles": np.quantile(distance[mask], [.1, .5, .9]).tolist(),
                           "signed_gap_quantiles": np.quantile(signed[mask], [.1, .5, .9]).tolist(),
                           "negative_normal_gap_samples": int(np.sum(signed[mask] < 0))}
    return {"distance": distance, "signed_normal_gap": signed,
            "tangential_offset": tangent, "regions": list(regions), "summary": summary}
