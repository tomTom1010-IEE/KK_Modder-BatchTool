"""Experimental density-controlled counterpart of the fixed-node cage field.

Reference-medium cage neighborhoods determine physical/geodesic support radii.
Every tested density uses those radii, not a fixed number of nearest controls.
This keeps smoothing scale approximately fixed while changing control density.
"""
import heapq
import numpy as np
from . import cage_profiles, cage_field


def _adjacency(points, faces):
    result = [dict() for _ in points]
    for face in faces:
        for a, b in zip(face, face[1:] + face[:1]):
            distance = float(np.linalg.norm(points[a] - points[b]))
            result[a][b] = distance; result[b][a] = distance
    return result


def _walk(graph, seed, *, count=None, radius=None):
    queue = [(0., seed)]; seen = set(); ids = []; distances = []
    while queue:
        distance, current = heapq.heappop(queue)
        if current in seen: continue
        if radius is not None and distance > radius and len(ids) >= 4: break
        seen.add(current); ids.append(current); distances.append(distance)
        if count is not None and len(ids) >= count: break
        for neighbor, length in graph[current].items():
            if neighbor not in seen: heapq.heappush(queue, (distance + length, neighbor))
    if len(ids) < 4: raise ValueError('Proxy component has fewer than four controls')
    return np.array(ids, int), np.array(distances)


def node_maps(source, target, reference, *, neighbors=24, regularization=.03):
    s, t = cage_profiles.pair(source, target)
    r = np.asarray(reference['points'], float)
    sg = _adjacency(s, source['faces']); rg = _adjacency(r, reference['faces'])
    reference_support = []
    for i in range(len(r)):
        ids, dist = _walk(rg, i, count=neighbors)
        reference_support.append((float(dist.max()), float(np.linalg.norm(r[ids] - r[i], axis=1).max() * 1.05)))
    rl = np.array(reference['regions']); sl = np.array(source['regions'])
    maps = np.empty((len(s), 3, 3)); prior = {}; counts = []; radii = []
    for i, p in enumerate(s):
        mask = sl == sl[i]
        if sl[i] not in prior: prior[sl[i]] = cage_field._global_linear(s[mask], t[mask])
        candidates = np.flatnonzero(rl == sl[i])
        ref = candidates[np.argmin(np.sum((r[candidates] - p) ** 2, axis=1))]
        path_radius, spatial_radius = reference_support[ref]
        ids, _ = _walk(sg, i, radius=path_radius * (1 + 1e-10))
        d = np.linalg.norm(s[ids] - p, axis=1)
        radius = max(spatial_radius, np.sort(d)[min(3, len(d)-1)] * 1.05, 1e-12)
        u = np.minimum(d / radius, 1.); w = (1-u)**4 * (4*u+1)
        w /= w.sum()
        a = np.einsum('k,ki->i', w, s[ids]); b = np.einsum('k,ki->i', w, t[ids])
        delta = s[ids] - a
        scale = max(float(np.sqrt(np.einsum('k,ki,ki->', w, delta, delta))), 1e-12)
        x = delta / scale; y = (t[ids] - b) / scale
        cov = np.einsum('k,ki,kj->ij', w, x, x)
        rhs = np.einsum('k,ki,kj->ij', w, x, y) + regularization * prior[sl[i]]
        maps[i] = np.linalg.solve(cov + regularization*np.eye(3), rhs)
        counts.append(int((w > 0).sum()));radii.append(radius)
    return maps, {'node_positive_support_quantiles':np.quantile(counts,[0,.5,.9,1]).tolist(),
                  'node_radius_quantiles':np.quantile(radii,[0,.5,.9,1]).tolist(),
                  'nonpositive_node_maps':int((np.linalg.det(maps)<=0).sum())}


def deform(points, regions, source, target, reference, *, neighbors=24, regularization=.03, chunk_size=384,
           prepared_maps=None):
    s,t = cage_profiles.pair(source,target)
    r = np.asarray(reference['points'],float);points=np.asarray(points,float)
    if prepared_maps is None:
        maps, report = node_maps(source,target,reference,neighbors=neighbors,regularization=regularization)
    else:
        maps, report = prepared_maps
        maps = np.asarray(maps, float)
        report = dict(report)
        if maps.shape != (len(s), 3, 3) or not np.isfinite(maps).all():
            raise ValueError('Prepared node maps must match this validated cage pair')
    shifts = t - np.einsum('vi,vij->vj',s,maps)
    family = cage_field._region_family
    sf=np.array([family(v) for v in source['regions']]);rf=np.array([family(v) for v in reference['regions']])
    pf=np.array([family(v) for v in regions])
    fitted=np.empty_like(points);linear=np.empty((len(points),3,3));counts=[];radii=[];fallback=0
    for start in range(0,len(points),chunk_size):
        q=points[start:start+chunk_size];labels=pf[start:start+len(q)]
        dr=np.sum((q[:,None,:]-r)**2,axis=2);dr[labels[:,None]!=rf]=np.inf
        if np.any(np.isfinite(dr).sum(axis=1)<neighbors):raise ValueError('Insufficient reference controls in geometry family')
        radius=np.sqrt(np.partition(dr,neighbors-1,axis=1)[:,neighbors-1])*1.05
        ds=np.sum((q[:,None,:]-s)**2,axis=2);ds[labels[:,None]!=sf]=np.inf
        minimum=np.sqrt(np.partition(ds,3,axis=1)[:,3])*1.05
        fallback+=int((minimum>radius).sum());radius=np.maximum(radius,minimum)
        u=np.minimum(np.sqrt(ds)/np.maximum(radius[:,None],1e-12),1.)
        w=(1-u)**4*(4*u+1);w/=w.sum(axis=1,keepdims=True)
        a=(w@maps.reshape(-1,9)).reshape(-1,3,3)
        fitted[start:start+len(q)]=np.einsum('vi,vij->vj',q,a)+w@shifts
        linear[start:start+len(q)]=a
        counts.extend((w>0).sum(axis=1).tolist());radii.extend(radius.tolist())
    condition=np.linalg.cond(linear)
    report.update({'method':'SEMANTIC_GRAPH_MATCHED_PHYSICAL_SUPPORT','regularization':regularization,
                   'reference_neighbors':neighbors,'query_support_quantiles':np.quantile(counts,[0,.5,.9,1]).tolist(),
                   'query_radius_quantiles':np.quantile(radii,[0,.5,.9,1]).tolist(),
                   'query_minimum_four_expansions':fallback,'nonpositive_blended_maps':int((np.linalg.det(linear)<=0).sum()),
                   'ill_conditioned_blended_maps':int((condition>100).sum()),
                   'determinant_scope':'Blended linear maps, not the full derivative of the field',
                   'collision_certified':False})
    if not np.isfinite(fitted).all():raise ValueError('Non-finite density field')
    return fitted, report, linear
