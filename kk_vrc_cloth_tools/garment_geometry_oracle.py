"""Blender-backed, retessellated geometry audit for arbitrary garment jobs.

This module replaces experiment-specific source paths and AST-loaded helpers.
It checks discrete triangle intersections and signed nearest-surface samples;
it does not implement continuous collision detection or certify a closed body.
"""
import json
from pathlib import Path
import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree
from .optimizer_validation import _crosses, check_surface
from .cage_ablation import quality
from .garment_pipeline_store import atomic_json, digest


def triangulate(points, faces):
    mesh = bpy.data.meshes.new('GarmentAuditTemporary')
    try:
        mesh.from_pydata(np.asarray(points).tolist(), [], faces); mesh.update(); mesh.calc_loop_triangles()
        return (np.array([t.vertices[:] for t in mesh.loop_triangles], int),
                np.array([t.polygon_index for t in mesh.loop_triangles], int))
    finally:
        bpy.data.meshes.remove(mesh)


def geometry(points, faces):
    tri, poly = triangulate(points, faces)
    return points, tri, poly, BVHTree.FromPolygons(points.tolist(), tri.tolist(), all_triangles=True)


def self_cross(g):
    p, t, poly, tree = g
    candidate = np.asarray(tree.overlap(tree), int).reshape(-1, 2)
    candidate = candidate[candidate[:, 0] < candidate[:, 1]]
    if len(candidate):
        a, b = t[candidate[:, 0]], t[candidate[:, 1]]
        candidate = candidate[~np.any(a[:, :, None] == b[:, None, :], axis=(1, 2))]
    if len(candidate):
        a, b = p[t[candidate[:, 0]]], p[t[candidate[:, 1]]]
        same = np.any(np.sum((a[:, :, None, :]-b[:, None, :, :])**2, axis=3) < 1e-16, axis=(1, 2))
        candidate = candidate[~same]
    hits = [(int(a), int(b)) for a, b in candidate if _crosses(p[t[a]], p[t[b]], 1e-8)]
    return hits, {tuple(sorted((int(poly[a]), int(poly[b])))) for a, b in hits}


def cross(a, b):
    pa, ta, pola, ba = a; pb, tb, polb, bb = b
    hits = [(i, j) for i, j in ba.overlap(bb) if _crosses(pa[ta[i]], pb[tb[j]], 1e-8)]
    return hits, {(int(pola[i]), int(polb[j])) for i, j in hits}


class GeometryOracle:
    def __init__(self, config, cache_dir):
        self.config = config; self.items = [dict(i) for i in config['items']]
        sources=[]; offset=0
        for it in self.items:
            with np.load(it['source_path'], allow_pickle=False) as d: p=d['points'].copy()
            it['start']=offset; it['end']=offset+len(p); offset+=len(p); sources.append(p)
            it['faces']=json.loads(Path(it['faces_path']).read_text(encoding='utf-8')) if 'faces_path' in it else it['faces']
        self.sources=sources; self.body_start=offset
        with np.load(config['body_path'], allow_pickle=False) as d:
            self.bp=d['points'].copy(); self.bt=d['triangles'].copy()
        self.bodytree=BVHTree.FromPolygons(self.bp.tolist(),self.bt.tolist(),all_triangles=True)
        key=digest({'sources':[digest(p) for p in sources],
                    'faces':[digest(i['faces']) for i in self.items],
                    'active':[i.get('dynamic',True) for i in self.items],
                    'oracle':digest(Path(__file__)),
                    'intersection':digest(Path(__file__).with_name('optimizer_validation.py')),
                    'blender':list(bpy.app.version)})
        path=Path(cache_dir)/(key+'-source-contacts.json')
        baseline=None
        if path.exists():
            try:
                saved=json.loads(path.read_text(encoding='utf-8'))
                if saved['key']==key and saved['checksum']==digest(saved['data']): baseline=saved['data']
            except (KeyError, ValueError, OSError): pass
        self.source_cache_hit=baseline is not None
        if baseline is None:
            geos=[geometry(p,it['faces']) for p,it in zip(sources,self.items)]
            baseline={'self':{},'layers':{}}
            for i,it in enumerate(self.items):
                if it.get('dynamic',True):
                    _,pairs=self_cross(geos[i]); baseline['self'][str(i)]=[list(a) for a in sorted(pairs)]
                for j in range(i+1,len(self.items)):
                    if not(it.get('dynamic',True) or self.items[j].get('dynamic',True)):continue
                    _,pairs=cross(geos[i],geos[j]);baseline['layers'][f'{i}:{j}']=[list(a) for a in sorted(pairs)]
            atomic_json(path,{'key':key,'checksum':digest(baseline),'data':baseline})
        self.oldself={int(k):{tuple(a) for a in v} for k,v in baseline['self'].items()}
        self.oldlayers={k:{tuple(a) for a in v} for k,v in baseline['layers'].items()}

    def query(self, x, full=False):
        import time
        tick=time.perf_counter(); x=np.asarray(x,float)
        if x.shape!=(self.body_start+len(self.bp),3) or not np.isfinite(x).all():
            raise ValueError('Incorrect or non-finite geometry query')
        if not np.array_equal(x[self.body_start:],self.bp): raise ValueError('Target body changed in query')
        geos=[]; contacts=[]; inside=[]; parts={}; layers={}
        export_keys=self.config.get('export_contact_identities',False)
        contact_keys=[];source_keys=[]
        totals={k:0 for k in ('body_crossings','body_inside_vertices','collapsed_triangles',
                             'extreme_stretch_edges','new_self_polygon_pairs','new_layer_polygon_pairs')}
        for i,it in enumerate(self.items):
            p=x[it['start']:it['end']];g=geometry(p,it['faces']);geos.append(g);_,t,poly,tree=g
            if not it.get('dynamic',True):continue
            hits,pairs=self_cross(g);new=pairs-self.oldself[i]
            if export_keys:
                contact_keys.extend((1,i,a,i,b) for a,b in sorted(pairs))
                source_keys.extend((1,i,a,i,b) for a,b in sorted(self.oldself[i]))
            for a,b in hits:
                if tuple(sorted((int(poly[a]),int(poly[b])))) in new:
                    contacts.append((t[a]+it['start'],t[b]+it['start'],1,(i,i)))
            bh=[(a,b) for a,b in tree.overlap(self.bodytree) if _crosses(p[t[a]],self.bp[self.bt[b]],1e-8)]
            contacts.extend((t[a]+it['start'],self.bt[b]+self.body_start,0,(i,-1)) for a,b in bh)
            if export_keys:
                contact_keys.extend(sorted({(0,i,int(poly[a]),-1,int(b)) for a,b in bh}))
            count=0;depth=0.
            for k,point in enumerate(p):
                h,n,f,d=self.bodytree.find_nearest(Vector(point));gap=float((Vector(point)-h).dot(n))
                if gap<.0003:inside.append((k+it['start'],list(h),list(n),gap))
                if gap<-.0001:count+=1;depth=max(depth,-gap)
            m=quality(self.sources[i],p,it['faces'])
            m.update(body_crossings=len(bh),body_inside_vertices=count,max_body_depth=depth,
                     new_self_polygon_pairs=len(new),source_self_polygon_pairs=len(self.oldself[i]),
                     self_polygon_pairs=len(pairs),self_triangle_pairs=len(hits))
            if full:
                check=check_surface(p,t,self.bp,self.bt)
                m['body_independent_samples']={k:a for k,a in check.items() if k not in
                    ('triangle_pairs','in_scope','excluded','first_triangle_pairs')}
                m['new_self_vertices']=sorted({v for a in new for f in a for v in it['faces'][f]})
            parts[it['name']]=m
            for k in totals:
                if k in m:totals[k]+=m[k]
        for i,it in enumerate(self.items):
            for j in range(i+1,len(self.items)):
                if not(it.get('dynamic',True) or self.items[j].get('dynamic',True)):continue
                hits,pairs=cross(geos[i],geos[j]);old=self.oldlayers[f'{i}:{j}'];new=pairs-old
                if export_keys:
                    contact_keys.extend((2,i,a,j,b) for a,b in sorted(pairs))
                    source_keys.extend((2,i,a,j,b) for a,b in sorted(old))
                _,ta,pa,_=geos[i];_,tb,pb,_=geos[j]
                for a,b in hits:
                    if (int(pa[a]),int(pb[b])) in new:
                        contacts.append((ta[a]+it['start'],tb[b]+self.items[j]['start'],2,(i,j)))
                layers[it['name']+' / '+self.items[j]['name']]={
                    'new_polygon_pairs':len(new),'source_polygon_pairs':len(old),
                    'polygon_pairs':len(pairs),'triangle_pairs':len(hits)}
                totals['new_layer_polygon_pairs']+=len(new)
        report={'case_id':self.config.get('case_id'),'parts':parts,'layers':layers,'totals':totals,
                'seconds':time.perf_counter()-tick,'retriangulated':True,'completed':True,
                'scope':[it['name'] for it in self.items if it.get('dynamic',True)],
                'source_cache_hit':self.source_cache_hit,
                'source_intersections_are_not_accepted_as_valid':True,
                'strict_contact_pass':all(totals[k]==0 for k in ('body_crossings','body_inside_vertices',
                                                               'new_self_polygon_pairs','new_layer_polygon_pairs')),
                'collision_certified':False}
        arrays={'a':np.array([c[0] for c in contacts],int).reshape(-1,3),
                'b':np.array([c[1] for c in contacts],int).reshape(-1,3),
                'kind':np.array([c[2] for c in contacts],int),
                'parts':np.array([c[3] for c in contacts],int).reshape(-1,2),
                'body_ids':np.array([c[0] for c in inside],int),
                'body_hits':np.array([c[1] for c in inside],float).reshape(-1,3),
                'body_normals':np.array([c[2] for c in inside],float).reshape(-1,3),
                'body_gaps':np.array([c[3] for c in inside],float)}
        if export_keys:
            arrays['contact_pair_keys']=np.asarray(contact_keys,np.int64).reshape(-1,5)
            arrays['source_contact_pair_keys']=np.asarray(source_keys,np.int64).reshape(-1,5)
        # Optional actual tessellation for geometric-normal objectives/audits.
        # Export what was just tested; never reuse a pre-deformation diagonal.
        for i,it in enumerate(self.items):
            if it['id'] in self.config.get('export_tessellation',[]):
                arrays['triangles_'+it['id']]=geos[i][1]+it['start']
                arrays['polygons_'+it['id']]=geos[i][2]
        return report,arrays
