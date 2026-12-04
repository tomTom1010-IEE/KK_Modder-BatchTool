"""Experimental source-derived fit fields and coherent free-region residuals.

All distances are world-space metres. Classification is frozen on the clean
source. Names of garments and animation bones are not classification inputs.
Fit strength and structural protection are independent, overlapping attributes.
"""
from dataclasses import dataclass, asdict
import numpy as np
from .garment_shape import edges_from_triangles, validate_points, residual_basis
from .garment_shape_contact import Surface, ShapeContact, barycentric


@dataclass(frozen=True)
class RegionOptions:
    fitted_radius_fraction: float = .04
    free_radius_fraction: float = .28
    smoothing_steps: int = 8
    neighbor_mix: float = .45
    fine_support_threshold: float = .08
    residual_penalty: float = 2.
    minimum_residual_penalty: float = .03
    thickness_radius_fraction: float = .035
    attachment_radius_fraction: float = .025
    thickness_weight: float = 50.
    attachment_weight: float = 30.


def semantic_family(label):
    label=str(label)
    return 'TORSO' if label in ('TORSO','CHEST_L','CHEST_R') else label


class OwnedSurface:
    """Body-part restricted correspondences; collision still uses full body."""
    def __init__(self, points, triangles, regions):
        self.points=validate_points(points);self.triangles=np.asarray(triangles,int)
        self.families=np.array([semantic_family(v) for v in regions]);self.cache={}

    def query(self, points, regions):
        p=validate_points(points);families=np.array([semantic_family(v) for v in regions])
        if families.shape!=(len(p),):raise ValueError('One ownership label per query vertex required')
        result=[np.zeros((len(p),3)),np.zeros((len(p),3)),np.zeros(len(p)),np.zeros(len(p)),np.zeros(len(p),int)]
        for family in np.unique(families):
            use=families==family
            if family not in self.cache:
                # Include incident boundary faces so a semantic seam is not a hole.
                face_ids=np.flatnonzero(np.any(self.families[self.triangles]==family,axis=1))
                if not len(face_ids):raise ValueError('Missing body ownership region: '+family)
                self.cache[family]=(Surface(self.points,self.triangles[face_ids],name=family),face_ids)
            surface,face_ids=self.cache[family];values=surface.query(p[use]);values=list(values)
            values[-1]=face_ids[values[-1]]
            for out,arr in zip(result,values):out[use]=arr
        return tuple(result)


def topology_smooth(values, triangles, *, steps=8, neighbor_mix=.45):
    """Graph smoothing never crosses disconnected coincident fabric sheets."""
    import scipy.sparse as sp
    a=np.asarray(values,float);e=edges_from_triangles(triangles);n=len(a)
    graph=sp.coo_matrix((np.ones(len(e)*2),(e.ravel(),e[:,::-1].ravel())),shape=(n,n)).tocsr()
    degree=np.asarray(graph.sum(1)).ravel();P=sp.diags(1/np.maximum(degree,1))@graph
    out=a.copy()
    for _ in range(steps):
        out=(1-neighbor_mix)*a+neighbor_mix*(P@out)
        out[degree==0]=a[degree==0]
    return np.clip(out,0,1)


def build_fit_field(source, triangles, source_body, regions, model, bone_ids, *, options=None, absolute_gap=None):
    o=options or RegionOptions();p=validate_points(source);ids=np.asarray(bone_ids,int)
    if not 0<=o.fitted_radius_fraction<o.free_radius_fraction:raise ValueError('Invalid fit-distance interval')
    hit,normal,distance,gap,face=source_body.query(p,regions)
    radius=np.array([max(float(b['radius']),1e-6) for b in model['bones']])[ids]
    u=np.clip((distance/radius-o.fitted_radius_fraction)/(o.free_radius_fraction-o.fitted_radius_fraction),0,1)
    raw=1-u*u*(3-2*u)
    # Small source penetrations are authored defects, not negative desired ease.
    strength=topology_smooth(raw,triangles,steps=o.smoothing_steps,neighbor_mix=o.neighbor_mix)
    linear=np.array([b['linear'] for b in model['bones']])[ids]
    scale=np.linalg.norm(np.einsum('nij,nj->ni',linear,normal),axis=1)
    wanted=np.maximum(gap,0)*scale
    if absolute_gap is not None:
        wanted=np.broadcast_to(np.asarray(absolute_gap,float),(len(p),)).copy()
        if not np.isfinite(wanted).all() or np.any(wanted<0):raise ValueError('Invalid absolute gap')
    return {'fit':strength,'raw_fit':raw,'source_distance':distance,'source_signed_gap':gap,
            'source_body_face':face,'source_body_hit':hit,'local_radius':radius,'wanted_gap':wanted,
            'ownership':np.array([semantic_family(v) for v in regions])}


class RegionalBasis:
    """Free vertices have coarse DOFs only; fit vertices get penalized detail.

Multiplying columns by a soft mask alone would not restrict DOFs. We remove
fine DOFs below a threshold and penalize actual residual amplitude elsewhere.
The shared coarse field remains movable for body collision and attachment.
"""
    def __init__(self, fit, options=None):
        self.fit=np.asarray(fit,float);self.options=options or RegionOptions()
        if not np.isfinite(self.fit).all() or np.any((self.fit<0)|(self.fit>1)):raise ValueError('Fit must be in [0,1]')

    def __call__(self,q,frames,stage,shape_options):
        import scipy.sparse as sp
        if len(q)!=len(self.fit):raise ValueError('Fit/vertex count mismatch')
        coarse=residual_basis(q,frames,shape_options.grid_spacing)
        if stage=='coarse':return coarse,sp.csr_matrix((coarse.shape[1],coarse.shape[1]))
        o=self.options;ids=np.flatnonzero(self.fit>o.fine_support_threshold)
        cols=(ids[:,None]*3+np.arange(3)).ravel()
        detail=residual_basis(q,frames,None)[:,cols]
        H=sp.hstack((coarse,detail),format='csr')
        penalty=o.minimum_residual_penalty+o.residual_penalty*((1-self.fit[ids])/np.maximum(self.fit[ids],1e-6))**2
        diagonal=np.concatenate((np.zeros(coarse.shape[1]),np.repeat(penalty,3)))
        return H,sp.diags(diagonal,format='csr')


class RegionalContact(ShapeContact):
    def __init__(self,*args,field,target_owned,regions,**kwargs):
        super().__init__(*args,**kwargs)
        self.field=field;self.target_owned=target_owned;self.regions=np.asarray(regions)
        # Suppress the old binary attraction, keeping its full-body collision.
        self.eligible[:]=False

    def __call__(self,x,stage,iteration,options,layers,self_contact):
        import scipy.sparse as sp
        from .garment_shape import point_constraints
        A,b,stats=super().__call__(x,stage,iteration,options,layers,self_contact)
        fit=self.field['fit'];active=np.flatnonzero(fit>.001)
        if not len(active):
            stats['fit_vertices']=0;stats['mean_fit_strength']=float(fit.mean())
            return A,b,stats
        # Only these vertices could contribute attraction. Full-body collision
        # above remains unpruned, including vertices deep inside the body.
        h,n,d,g,f=self.target_owned.query(x[active],self.regions[active])
        use=g>=options.minimum_gap;ids=active[use]
        wanted=np.maximum(self.field['wanted_gap'][ids],options.minimum_gap)
        a,rhs=point_constraints(ids,n[use],np.sum(h[use]*n[use],axis=1)+wanted,
                                options.fitting_weight*fit[ids],len(x))
        stats['fit_vertices']=int((fit>.001).sum());stats['mean_fit_strength']=float(fit.mean())
        return sp.vstack((A,a),format='csr'),np.concatenate((b,rhs)),stats


class RadiusSurface(Surface):
    """Exact layer queries inside a conservative proximity broad phase.

Nearest vertex distance minus the largest triangle diameter is a lower bound
on surface distance. Pruned queries are provably outside the active radius.
Only use this oracle where an explicit distance gate already exists.
"""
    def __init__(self,*args,query_radius=.025,**kwargs):
        from scipy.spatial import cKDTree
        super().__init__(*args,**kwargs)
        self.query_radius=query_radius;self.tree=cKDTree(self.points)
        e=edges_from_triangles(self.triangles)
        self.diameter=float(np.linalg.norm(self.points[e[:,0]]-self.points[e[:,1]],axis=1).max())

    def query(self,points,chunk=1024):
        p=validate_points(points);nearest,_=self.tree.query(p,workers=1)
        use=nearest-self.diameter<=self.query_radius
        hit=p.copy();normal=np.zeros_like(p);distance=np.full(len(p),np.inf);gap=distance.copy();ids=np.zeros(len(p),int)
        if use.any():
            h,n,d,g,f=super().query(p[use],chunk)
            hit[use]=h;normal[use]=n;distance[use]=d;gap[use]=g;ids[use]=f
        return hit,normal,distance,gap,ids


def source_structure(source, reference, triangles, radius, *, options=None):
    """Conservative source stencils for opposite thin sheets and connections.

Only nonlocal pairs are considered; two-ring neighbors are excluded. Thickness
needs opposite surface normals and predominantly normal separation. Connection
candidates are between distinct connected components within a small source gap.
These geometric candidates must be visualized/reviewed, not treated as semantics.
"""
    import scipy.sparse as sp
    from scipy.sparse.csgraph import connected_components
    from scipy.spatial import cKDTree
    import trimesh
    o=options or RegionOptions();p=validate_points(source);q=validate_points(reference);t=np.asarray(triangles,int);n=len(p)
    edges=edges_from_triangles(t)
    graph=sp.coo_matrix((np.ones(len(edges)*2),(edges.ravel(),edges[:,::-1].ravel())),shape=(n,n)).tocsr()
    nc,labels=connected_components(graph,directed=False)
    mesh=trimesh.Trimesh(vertices=p,faces=t,process=False)
    vn=np.asarray(mesh.vertex_normals);fn=np.asarray(mesh.face_normals)
    neighborhood=[{i} for i in range(n)]
    for a,b in edges:neighborhood[a].add(int(b));neighborhood[b].add(int(a))
    neighborhood=[set().union(*(neighborhood[j] for j in row)) for row in neighborhood]
    _,near=cKDTree(p[t].mean(1)).query(p,k=min(48,len(t)),workers=1)
    if near.ndim==1:near=near[:,None]
    vs=[];fs=[]
    for i,row in enumerate(near):
        good=[int(f) for f in row if not any(int(j) in neighborhood[i] for j in t[f])]
        vs.extend([i]*len(good));fs.extend(good)
    vi=np.asarray(vs,int);fi=np.asarray(fs,int)
    if not len(vi):
        return {'indices':np.empty((0,4),int),'coefficients':np.empty((0,4)),'kind':np.empty(0,int),
                'component':labels,'protected':np.zeros(n,bool),'candidate_count':np.array(0)}
    hit=trimesh.triangles.closest_point(p[t[fi]],p[vi]);delta=p[vi]-hit;distance=np.linalg.norm(delta,axis=1)
    normalsep=abs(np.sum(delta*fn[fi],axis=1));opposed=np.sum(vn[vi]*fn[fi],axis=1)<-.35
    distinct=labels[vi]!=labels[t[fi,0]]
    radius=np.broadcast_to(np.asarray(radius,float),(n,))
    thin=(distance>2e-5)&(distance<radius[vi]*o.thickness_radius_fraction)&(normalsep>.55*distance)&opposed&~distinct
    connection=distinct&(distance<radius[vi]*o.attachment_radius_fraction)
    kind=np.where(thin,1,np.where(connection,2,0));good=kind>0
    vi,fi,hit,distance,kind=vi[good],fi[good],hit[good],distance[good],kind[good]
    # At most one stencil per kind/vertex, favoring the closest valid source pair.
    order=np.lexsort((distance,vi,kind));vi,fi,hit,kind=vi[order],fi[order],hit[order],kind[order]
    keep=np.ones(len(vi),bool)
    if len(vi)>1:keep[1:]=(vi[1:]!=vi[:-1])|(kind[1:]!=kind[:-1])
    vi,fi,hit,kind=vi[keep],fi[keep],hit[keep],kind[keep]
    bary=barycentric(hit,p[t[fi]]) if len(vi) else np.empty((0,3))
    indices=np.column_stack((vi,t[fi]));coefficients=np.column_stack((np.ones(len(vi)),-bary))
    protected=np.zeros(n,bool);protected[indices.ravel()]=True
    return {'indices':indices,'coefficients':coefficients,'kind':kind,'component':labels,
            'protected':protected,'candidate_count':np.array(len(vs))}


class StructureConstraints:
    """Rotate source offsets, preserving thickness/attachment in a coupled solve."""
    def __init__(self,reference,structure,options=None):
        import scipy.sparse as sp
        self.q=validate_points(reference);self.data=structure;self.options=options or RegionOptions()
        ids=structure['indices'];coef=structure['coefficients'];m=len(ids);self.n=len(self.q)
        self.offset=np.sum(self.q[ids]*coef[:,:,None],axis=1)
        weight=np.where(structure['kind']==1,self.options.thickness_weight,self.options.attachment_weight)
        self.scale=np.sqrt(weight)
        scalar=sp.coo_matrix(((coef*self.scale[:,None]).ravel(),(np.repeat(np.arange(m),4),ids.ravel())),shape=(m,self.n)).tocsr()
        self.A=sp.kron(scalar,sp.eye(3),format='csr')

    def __call__(self,x,rotations,stage,iteration):
        ids=self.data['indices'];coef=self.data['coefficients'];kind=self.data['kind']
        if len(ids):
            averaged=(rotations[ids[:,0]]+np.einsum('mi,mijk->mjk',-coef[:,1:],rotations[ids[:,1:]]))*.5
            u,_,vt=np.linalg.svd(averaged);fix=np.ones((len(ids),3));fix[:,-1]=np.linalg.det(u@vt)
            r=(u*fix[:,None,:])@vt
            wanted=np.einsum('mi,mij->mj',self.offset,r)
            rhs=(wanted*self.scale[:,None]).ravel()
        else:rhs=np.zeros(0)
        return self.A,rhs,{'thickness_stencils':int((kind==1).sum()),'connection_stencils':int((kind==2).sum())}


def field_summary(field,structure=None):
    fit=field['fit']
    result={'vertices':len(fit),'fitted_vertices':int((fit>=.65).sum()),'transition_vertices':int(((fit>.08)&(fit<.65)).sum()),
            'free_vertices':int((fit<=.08).sum()),'mean_fit':float(fit.mean()),
            'source_distance_mm_quantiles':np.percentile(field['source_distance']*1000,[0,25,50,75,100]).tolist()}
    if structure is not None:result.update({'components':int(structure['component'].max()+1),
        'thickness_stencils':int((structure['kind']==1).sum()),'connection_stencils':int((structure['kind']==2).sum()),
        'protected_vertices':int(structure['protected'].sum())})
    return result
