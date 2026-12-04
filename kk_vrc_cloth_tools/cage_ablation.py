"""Three controlled static-geometry variants using the same paired cages.

A: spatial normalized displacement (HoTools-style Wendland kernel).
B: semantic, topology-neighborhood local affine proxy field.
C: B followed by screened residual/contact refinement of the assembled outfit.

References are evaluated world-space snapshots, not live weight-transfer data.
This module neither changes source assets nor claims collision certification.
"""
import time
import json
import re
from pathlib import Path
import bpy
import numpy as np
from mathutils import Vector
from mathutils.kdtree import KDTree
from mathutils.bvhtree import BVHTree
from . import cage_blender as geometry, cage_field, cage_refine, cage_profiles


VARIANTS = ('A_DISPLACEMENT', 'B_SEMANTIC', 'C_CONSTRAINED')


def deform(points, regions, source, target, *, variant='B_SEMANTIC', neighbors=24):
    if variant not in VARIANTS:
        raise ValueError('Unknown cage ablation variant')
    semantic = variant != 'A_DISPLACEMENT'
    if semantic:
        fitted, report, linear = cage_field.graph_deform(points, source, target, regions, neighbors=neighbors)
    else:
        binding = cage_field.bind(points, source, neighbors=neighbors, method='HOTOOLS_DISPLACEMENT')
        fitted, report, linear = cage_field.evaluate(binding, source, target)
    report['variant'] = variant
    if semantic and (report['nonpositive_local_determinants'] or report['ill_conditioned_local_transforms']):
        raise ValueError('The semantic cage field contains reversed/compressed local maps; review the pair')
    return fitted, report, linear


def _query(tree, points):
    closest = np.empty_like(points); normals = np.empty_like(points)
    for i, point in enumerate(points):
        hit, normal, face, _ = tree.find_nearest(Vector(point))
        if hit is None:
            raise ValueError('Contact reference has no nearest surface')
        closest[i] = hit; normals[i] = normal
    return closest, normals, np.einsum('vi,vi->v', points - closest, normals)


def _coherence_edges(source, faces, regions, radius):
    edges = cage_refine.edges_from_faces(faces)
    existing = set(map(tuple, edges))
    tree = KDTree(len(source))
    for i, v in enumerate(source): tree.insert(Vector(v), i)
    tree.balance()
    normals = cage_refine.vertex_normals(source, faces)
    extra = set()
    for i, v in enumerate(source):
        for _, j, distance in tree.find_n(Vector(v), 5):
            if i == j or distance > radius or regions[i] != regions[j]: continue
            edge = tuple(sorted((i, j)))
            if edge in existing: continue
            if abs(normals[i] @ normals[j]) > .65:
                extra.add(edge)
    return np.asarray(sorted(existing | extra), dtype=np.int64), len(extra)


def refine_outfit(source, candidate, faces, regions, source_body, target_body, *,
                  minimum_gap=.0007, close_range=.015, absolute_gap=None,
                  iterations=16, max_displacement=.04, coherence_radius=.0015,
                  progress=None, part_ids=None):
    """Residual-only fitting; loose parts have no nearest-surface attraction.

Close-contact eligibility and source ease are measured before transfer. Contact
barriers apply to all vertices; free panels remain anchored to their B silhouette.
Nearby source layers/seams share a residual graph. Face interiors and edge midpoints
also drive corrections. Final acceptance is a separate triangle-level check.

absolute_gap is optional and applies only to the near-body fitting band. Distances
are world units (meters in the current library), never inferred display units.
"""
    if minimum_gap < 0 or close_range <= 0 or max_displacement <= 0 or iterations < 1:
        raise ValueError('Invalid fitting distances or iteration count')
    if absolute_gap is not None and absolute_gap < minimum_gap:
        raise ValueError('Absolute gap cannot be below the contact minimum')
    start = time.perf_counter()
    source, candidate = np.asarray(source, float), np.asarray(candidate, float)
    body_tree = geometry._tree(target_body)
    src_close, src_normal, src_distance = geometry.nearest_samples(source, source_body)
    source_gap = np.einsum('vi,vi->v', source - src_close, src_normal)
    eligible = (src_distance < close_range) & (source_gap > -.003)
    # Preserve regional fit proportion; do not make a skirt hem chase a nearest leg.
    ratio = np.linalg.norm(np.ptp(target_body['points'], axis=0)) / np.linalg.norm(np.ptp(source_body['points'], axis=0))
    wanted = np.maximum(source_gap * ratio, minimum_gap)
    if absolute_gap is not None: wanted[:] = absolute_gap
    edges, extra_edges = _coherence_edges(source, faces, regions, coherence_radius)
    original_edges = cage_refine.edges_from_faces(faces)
    triangles = geometry._triangles(faces)
    # Fixed connectivity and reference positions, evaluated at the current result.
    groups = [triangles, original_edges]
    current = candidate.copy(); history = []
    for iteration in range(iterations):
        closest, normals, gap = _query(body_tree, current)
        penetration = gap < minimum_gap
        fitting = eligible & ~penetration
        move = np.maximum(minimum_gap - gap, 0.)
        move[fitting] = .3 * (wanted[fitting] - gap[fitting])
        weight = np.where(penetration, 50., np.where(fitting, 4., 0.))
        desired = current - candidate + move[:, None] * normals
        rhs = desired * weight[:, None]
        if iteration % 3 == 0 or iteration >= iterations - 3:
            for indices in groups:
                samples = current[indices].mean(axis=1)
                _, sn, sg = _query(body_tree, samples)
                bad = sg < minimum_gap
                if np.any(bad):
                    ids = indices[bad]
                    residual = (current[ids] - candidate[ids]).mean(axis=1)
                    correction = residual + (minimum_gap - sg[bad])[:, None] * sn[bad]
                    for column in range(indices.shape[1]):
                        np.add.at(rhs, ids[:, column], correction * 15.)
                        np.add.at(weight, ids[:, column], 15.)
        desired = rhs / np.maximum(weight, 1e-20)[:, None]
        residual = cage_refine.smooth_residual(desired, weight, edges, regularization=2.,
                                               anchor=.15, iterations=24, initial=current-candidate)
        length = np.linalg.norm(residual, axis=1)
        residual *= np.minimum(1., max_displacement / np.maximum(length, 1e-20))[:, None]
        proposed = candidate + residual
        step = np.linalg.norm(proposed - current, axis=1)
        # Conservative trust region per iteration; large drift remains a review flag.
        proposed = current + (proposed-current) * np.minimum(1., .006 / np.maximum(step, 1e-20))[:, None]
        current = proposed
        item = {'iteration': iteration + 1, 'penetrating_vertices': int(np.sum(gap < -.0001)),
                'max_oriented_depth': float(max(0., -gap.min())), 'max_step': float(step.max())}
        history.append(item)
        if progress: progress(item)
    current, triangle_report = repair_triangle_contacts(current, faces, target_body, edges=edges,
                                  minimum_gap=minimum_gap, progress=progress)
    layer_report = None
    post_layer_report = None
    if part_ids is not None:
        current, layer_report = preserve_layers(source, current, faces, part_ids, source_body,
                                               edges=edges, progress=progress)
        current, post_layer_report = repair_triangle_contacts(current, faces, target_body, edges=edges,
                                  minimum_gap=minimum_gap, progress=progress)
    _, _, gap = _query(body_tree, current)
    return current, {'kind': 'screened residual/contact refinement', 'iterations': history,
                     'near_body_vertices': int(eligible.sum()), 'free_vertices': int((~eligible).sum()),
                     'coherence_edges': extra_edges, 'minimum_gap': minimum_gap,
                     'close_range': close_range, 'absolute_gap': absolute_gap,
                     'max_displacement_allowed': max_displacement,
                     'max_actual_displacement': float(np.linalg.norm(current-candidate, axis=1).max()),
                     'residual_penetrating_vertices': int(np.sum(gap < -.0001)),
                     'max_residual_depth': float(max(0., -gap.min())),
                     'seconds': time.perf_counter()-start,
                     'triangle_contact_refinement':triangle_report,
                     'post_layer_contact':post_layer_report,
                     'layer_refinement':layer_report,
                     'status': 'REVIEW_REQUIRED', 'collision_certified': False}


def repair_triangle_contacts(points, faces, body, *, edges=None, minimum_gap=.0007,
                             iterations=10, progress=None):
    """Adaptive narrow-phase barriers for crossings missed by fixed face samples.

Moves residuals around an intersecting face with a small trust region. It does
not subdivide or change garment topology, and reports unresolved crossings.
"""
    from .optimizer_validation import _crosses
    triangles=geometry._triangles(faces); body_triangles=geometry._triangles(body['faces'])
    bp=np.asarray(body['points']);base=np.asarray(points,float);current=base.copy()
    tree=BVHTree.FromPolygons(bp.tolist(),body_triangles.tolist(),all_triangles=True)
    if edges is None:edges=cage_refine.edges_from_faces(faces)
    normals=geometry._crosses(bp,body_triangles)
    normals/=np.maximum(np.linalg.norm(normals,axis=1),1e-20)[:,None]
    history=[]
    for iteration in range(iterations):
        ct=BVHTree.FromPolygons(current.tolist(),triangles.tolist(),all_triangles=True)
        pairs=[(i,j) for i,j in ct.overlap(tree) if _crosses(current[triangles[i]],bp[body_triangles[j]],1e-8)]
        hit,n,gap=_query(tree,current)
        bad=gap<minimum_gap*.5
        interiors=[]
        if not pairs and not np.any(bad):
            for ids in (triangles,cage_refine.edges_from_faces(faces)):
                _,sn,sg=_query(tree,current[ids].mean(axis=1))
                negative=sg<-.0001
                if np.any(negative):interiors.append((ids[negative],sn[negative],sg[negative]))
        item={'triangle_iteration':iteration+1,'crossing_pairs':len(pairs),'low_gap_vertices':int(bad.sum()),
              'penetrating_interior_samples':sum(len(row[0]) for row in interiors)}
        history.append(item)
        if progress:progress(item)
        if not pairs and not np.any(bad) and not interiors:break
        rhs=np.zeros_like(current);strength=np.zeros(len(current))
        for i,j in pairs:
            ids=triangles[i];normal=normals[j]
            depth=float((bp[body_triangles[j]]@normal).max()-(current[ids]@normal).min()+minimum_gap)
            if depth<=0:continue
            delta=min(depth,.003)*normal
            np.add.at(rhs,ids,delta*60.);np.add.at(strength,ids,60.)
        rhs[bad]+=(minimum_gap-gap[bad])[:,None]*n[bad]*80.;strength[bad]+=80.
        for ids,sn,sg in interiors:
            correction=(minimum_gap-sg)[:,None]*sn
            for column in range(ids.shape[1]):
                np.add.at(rhs,ids[:,column],correction*80.);np.add.at(strength,ids[:,column],80.)
        increment=cage_refine.smooth_residual(rhs/np.maximum(strength,1e-20)[:,None],strength,edges,
                                             regularization=1.,anchor=.1,iterations=20)
        length=np.linalg.norm(increment,axis=1)
        current+=increment*np.minimum(1.,.003/np.maximum(length,1e-20))[:,None]
    return current,{'iterations':history,'max_correction':float(np.linalg.norm(current-base,axis=1).max()),
                    'collision_certified':False}


def preserve_layers(source, current, faces, part_ids, source_body, *, edges=None,
                    radius=.012, iterations=12, max_correction=.015, progress=None):
    """Infer local layer order from original surfaces, then keep fixed anchors.

No garment-name rules: an admitted outer sample lies outside a nearby similarly
oriented surface which was closer to the source body. Original intersections and
ambiguous ordering are not treated as positive clearance constraints. The resulting
report explicitly covers sampled anchors, not all inter-layer intersections.
"""
    source=np.asarray(source,float);current=np.asarray(current,float).copy();base=current.copy()
    part_ids=np.asarray(part_ids);tri=geometry._triangles(faces)
    if len(part_ids)!=len(source):raise ValueError('Part IDs differ from garment vertex count')
    if edges is None:edges=cage_refine.edges_from_faces(faces)
    _,_,body_distance=geometry.nearest_samples(source,source_body)
    vn=cage_refine.vertex_normals(source,faces)
    best=np.full(len(source),np.inf);anchors={}
    for part in np.unique(part_ids):
        ids=np.flatnonzero(np.all(part_ids[tri]==part,axis=1))
        if not len(ids):continue
        local_tri=tri[ids];points=source[local_tri.reshape(-1)]
        low,high=points.min(0)-radius,points.max(0)+radius
        queries=np.flatnonzero((part_ids!=part)&np.all((source>=low)&(source<=high),axis=1))
        tree=BVHTree.FromPolygons(source.tolist(),local_tri.tolist(),all_triangles=True)
        for i in queries:
            hit,normal,index,distance=tree.find_nearest(Vector(source[i]))
            if hit is None or distance>radius or distance>=best[i]:continue
            normal=np.asarray(normal);gap=float((source[i]-np.asarray(hit))@normal)
            if gap<.0002 or gap<distance*.65 or vn[i]@normal<.35:continue
            vertices=local_tri[index];a,b,c=source[vertices]
            d=b-a;f=c-a;v=np.asarray(hit)-a
            matrix=np.array([[d@d,d@f],[d@f,f@f]])
            if abs(np.linalg.det(matrix))<1e-20:continue
            uv=np.linalg.solve(matrix,np.array([v@d,v@f]));bary=np.array([1-uv.sum(),*uv])
            if body_distance[i] < bary@body_distance[vertices]+.0002:continue
            anchors[int(i)]=(vertices,bary,gap);best[i]=distance
    if not anchors:return current,{'anchor_count':0,'status':'No unambiguous nearby layer ordering'}
    outer=np.array(list(anchors));inner=np.array([a[0] for a in anchors.values()])
    bary=np.array([a[1] for a in anchors.values()]);wanted=np.array([a[2] for a in anchors.values()])
    wanted=np.clip(wanted,.0007,.006)
    history=[]
    for step in range(iterations):
        q=current[inner];normal=np.cross(q[:,1]-q[:,0],q[:,2]-q[:,0])
        normal/=np.maximum(np.linalg.norm(normal,axis=1),1e-20)[:,None]
        position=np.einsum('vi,vij->vj',bary,q)
        gap=np.einsum('vi,vi->v',current[outer]-position,normal)
        active=gap<wanted
        item={'layer_iteration':step+1,'violating_anchors':int(active.sum()),
              'reversed_order_anchors':int(np.sum(gap<-.0001))}
        history.append(item)
        if progress:progress(item)
        if not np.any(active):break
        desired=np.zeros_like(current);strength=np.zeros(len(current))
        desired[outer[active]]=(wanted[active]-gap[active])[:,None]*normal[active]
        strength[outer[active]]=50.
        increment=cage_refine.smooth_residual(desired,strength,edges,anchor=.3,regularization=2.,iterations=22)
        length=np.linalg.norm(increment,axis=1)
        current+=increment*np.minimum(1.,.003/np.maximum(length,1e-20))[:,None]
        delta=current-base;length=np.linalg.norm(delta,axis=1)
        current=base+delta*np.minimum(1.,max_correction/np.maximum(length,1e-20))[:,None]
    # Fixed anchors are only a surrogate. Reject their trial if real crossings
    # between any represented pair of parts increase, even if anchor loss falls.
    pairs={tuple(sorted((int(part_ids[i]),int(part_ids[j[0]])))) for i,j in zip(outer,inner)}
    by_part={int(part):tri[np.all(part_ids[tri]==part,axis=1)] for part in np.unique(part_ids)}
    checks=[]
    from .optimizer_validation import _crosses
    for a,b in sorted(pairs):
        counts=[]
        for positions in (base,current):
            ta,tb=by_part[a],by_part[b]
            va=BVHTree.FromPolygons(positions.tolist(),ta.tolist(),all_triangles=True)
            vb=BVHTree.FromPolygons(positions.tolist(),tb.tolist(),all_triangles=True)
            counts.append(sum(_crosses(positions[ta[i]],positions[tb[j]],1e-8) for i,j in va.overlap(vb)))
        checks.append({'parts':[a,b],'before':counts[0],'trial':counts[1]})
    accepted=all(row['trial']<=row['before'] for row in checks)
    trial_correction=float(np.linalg.norm(current-base,axis=1).max())
    if not accepted:current=base
    return current,{'anchor_count':len(outer),'iterations':history,'accepted':accepted,
                    'crossing_checks':checks,'trial_maximum_correction':trial_correction,
                    'maximum_correction':float(np.linalg.norm(current-base,axis=1).max()),
                    'scope':'Source layer anchors with pairwise crossing regression gate; unresolved layering needs review'}


def quality(before, after, faces):
    edges = cage_refine.edges_from_faces(faces)
    old = np.linalg.norm(before[edges[:, 1]]-before[edges[:, 0]], axis=1)
    new = np.linalg.norm(after[edges[:, 1]]-after[edges[:, 0]], axis=1)
    good = old > 1e-8
    stretch = new[good] / old[good]
    tri = geometry._triangles(faces)
    area0 = np.linalg.norm(geometry._crosses(before, tri),axis=1)
    area1 = np.linalg.norm(geometry._crosses(after, tri),axis=1)
    return {'edge_stretch_quantiles':np.quantile(stretch,[0,.01,.5,.99,1]).tolist(),
            'collapsed_triangles':int(np.sum((area0>1e-12)&(area1<area0*1e-3))),
            'extreme_stretch_edges':int(np.sum((stretch<.2)|(stretch>5.))),
            'interpretation':'Includes intended body scaling; not a correspondence-error metric'}


def fit_outfit_copies(garments, source_cage, target_cage, source_body, target_body, *,
                      variants=VARIANTS, neighbors=24, minimum_gap=.0007,
                      close_range=.015, absolute_gap=None, cache_directory=None):
    """Blender/UI entry point; assemble selected layers before C, output copies.

Callers normalize their reviewed source/target references to flat feet first.
No weight or bone operations occur here. target_body is a full-resolution geometry
snapshot (e.g. the normal-foot/shape-template hybrid), not the low-resolution cage.
"""
    from . import cage_baseline
    from .optimizer_validation import check_surface
    source=geometry.read_profile_object(source_cage);target=geometry.read_profile_object(target_cage)
    cage_profiles.pair(source,target)
    if source.get('metadata',{}).get('foot_baseline')!='FLAT' or target.get('metadata',{}).get('foot_baseline')!='FLAT':
        raise ValueError('Use paired cages captured with a reviewed flat-foot baseline')
    source_snapshot=geometry.capture(source_body)
    expected=source.get('metadata',{}).get('reference_body',{}).get('geometry_fingerprint')
    if expected and expected!=source_snapshot['metadata']['geometry_fingerprint']:
        raise ValueError('The source body differs from its flat-foot cage capture')
    if not np.isclose(source['unit_scale'],bpy.context.scene.unit_settings.scale_length):
        raise ValueError('Scene units differ from the cage library')
    garments=list(dict.fromkeys(garments))
    if not garments:raise ValueError('Select at least one garment mesh')
    if any(v not in VARIANTS for v in variants):raise ValueError('Unknown fitting variant')
    data=[];offset=0;faces=[];regions=[];part_ids=[]
    report={'status':'STATIC_REVIEW_REQUIRED','variants':list(variants),'parts':{},'weight_transfer':False}
    needs_semantic=any(v!='A_DISPLACEMENT' for v in variants)
    for part_id,obj in enumerate(garments):
        if obj.get('geometry_fit_variant'):
            raise ValueError('Select an original/flat input, not an already fitted candidate: '+obj.name)
        snap=geometry.capture(obj)
        if obj.get('geometry_regions'):
            snap['regions']=json.loads(obj['geometry_regions'])
        snap['object']=obj;snap['offset']=(offset,offset+len(snap['points']))
        faces.extend([[i+offset for i in f] for f in snap['faces']]);regions.extend(snap['regions'])
        part_ids.extend([part_id]*len(snap['points']));offset+=len(snap['points'])
        item={};report['parts'][obj.name]=item
        if 'A_DISPLACEMENT' in variants:
            snap['A_DISPLACEMENT'],item['A_DISPLACEMENT'],_=deform(snap['points'],snap['regions'],source,target,variant='A_DISPLACEMENT',neighbors=neighbors)
        if needs_semantic:
            reused=False;binding=None;path=None
            if cache_directory:
                path=Path(cache_directory)/(re.sub(r'[^\w.-]','_',obj.name)+'.graph.json')
                if path.is_file():
                    try:
                        binding=cage_field.load_graph_binding(path)
                        q=binding['queries'];nodes=binding['nodes']
                        reused=(q['header']['point_fingerprint']==cage_profiles.array_digest(snap['points'])
                                and q['header']['source_fingerprint']==cage_profiles.fingerprint(source)
                                and q['header']['neighbors']==min(neighbors,len(source['points']))
                                and nodes['header']['regularization']==cage_field.DEFAULT_REGULARIZATION
                                and binding['regions']==snap['regions'])
                    except (ValueError,KeyError,OSError):reused=False
            if not reused:
                binding=cage_field.bind_graph(snap['points'],source,snap['regions'],neighbors=neighbors)
                if path:cage_field.save_graph_binding(binding,path)
            fitted,diagnostic,_=cage_field.evaluate_graph(binding,source,target)
            if diagnostic['nonpositive_local_determinants'] or diagnostic['ill_conditioned_local_transforms']:
                raise ValueError('Review reversed/compressed semantic field on '+obj.name)
            diagnostic['binding_reused']=reused
            snap['B_SEMANTIC']=fitted;item['B_SEMANTIC']=diagnostic
        data.append(snap)
    if 'C_CONSTRAINED' in variants:
        result,refinement=refine_outfit(np.vstack([s['points'] for s in data]),
            np.vstack([s['B_SEMANTIC'] for s in data]),faces,regions,source_snapshot,target_body,
            minimum_gap=minimum_gap,close_range=close_range,absolute_gap=absolute_gap,part_ids=part_ids)
        report['refinement']=refinement
        for s in data:
            a,b=s['offset'];s['C_CONSTRAINED']=result[a:b]
    outputs={}
    for variant in variants:
        collection=bpy.data.collections.new('Geometry Fit '+variant)
        bpy.context.scene.collection.children.link(collection);outputs[variant]=[]
        for s in data:
            obj=s['object'];points=s[variant]
            col=check_surface(points,geometry._triangles(s['faces']),target_body['points'],geometry._triangles(target_body['faces']))
            item=report['parts'][obj.name].setdefault(variant,{})
            item['contact']={k:v for k,v in col.items() if k not in {'triangle_pairs','in_scope','excluded'}}
            item['quality']=quality(s['points'],points,s['faces'])
            candidate=cage_baseline.static_copy(obj,points,collection=collection,suffix='.'+variant,report=item)
            candidate['geometry_fit_variant']=variant
            candidate['geometry_fit_source']=obj.name
            outputs[variant].append(candidate)
    return outputs,report
