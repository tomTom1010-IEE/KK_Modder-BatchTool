"""Experimental source-relative shape objectives for local contact solves.

Coordinates/reference are metres; QP increments and residuals are millimetres.
No mesh/rig data are written. Differential coordinates are a bending surrogate,
not a shell constitutive law. Exact geometry acceptance remains external.
"""
from dataclasses import dataclass
import numpy as np
from .garment_shape import differential_system,local_rotations


@dataclass(frozen=True)
class SurfaceOptions:
    membrane_weight: float = 8.
    differential_weight: float = 20.


def restrict_operator(operator, global_vertices, index, variable_count):
    """Restrict free columns, retaining equations coupled to fixed vertices."""
    import scipy.sparse as sp
    use=np.flatnonzero(index[global_vertices]>=0)
    cols=(use[:,None]*3+np.arange(3)).ravel()
    A=operator[:,cols].tocoo()
    remap=(index[global_vertices[use,None]]*3+np.arange(3)).ravel()
    return sp.coo_matrix((A.data,(A.row,remap[A.col])),shape=(operator.shape[0],variable_count)).tocsr()


class SurfaceObjective:
    """ARAP triangle-edge metric plus rotated reference Laplacian residuals.

Both terms are source-relative, so authored curvature is not penalized toward
zero. Rotations are frozen for a local/global QP and refreshed every step.
"""
    def __init__(self,reference,parts,options=None,*,rotation_provider=None):
        import scipy.sparse as sp
        self.q=np.asarray(reference,float);self.options=options or SurfaceOptions();self.parts=[]
        self.rotation_provider=rotation_provider
        for vertices,triangles in parts:
            ids=np.asarray(vertices,int);q=self.q[ids];e,w,E,L=differential_system(q,triangles)
            self.parts.append((ids,e,w,E,L,sp.kron(E,sp.eye(3),format='csr'),sp.kron(L,sp.eye(3),format='csr'),L@q))
    def __call__(self,x,roi,index):
        import scipy.sparse as sp
        m=len(roi)*3;P=sp.csr_matrix((m,m));linear=np.zeros(m);rows=0;energy=0.
        for ids,e,w,E,L,E3,L3,lap in self.parts:
            if not np.any(index[ids]>=0):continue
            q=self.q[ids];current=x[ids]
            R=(local_rotations(q,current,e,w) if self.rotation_provider is None
               else self.rotation_provider(q,current,e,w))
            if R.shape!=(len(q),3,3) or not np.isfinite(R).all():
                raise ValueError('Invalid source rotation field')
            wanted=np.einsum('vi,vij->vj',q[e[:,1]]-q[e[:,0]],(R[e[:,0]]+R[e[:,1]])*.5)
            delta=(wanted-E@current)*1000
            wanted_lap=np.einsum('vi,vij->vj',lap,R)
            ld=(wanted_lap-L@current)*1000
            for operator,residual,weight in ((E3,delta,self.options.membrane_weight),(L3,ld,self.options.differential_weight)):
                A=restrict_operator(operator,ids,index,m);use=np.diff(A.indptr)>0;A=A[use];b=residual.ravel()[use]
                P+=weight*(A.T@A);linear-=2*weight*(A.T@b);rows+=len(b);energy+=weight*float(b@b)
        return P,linear,{'shape_rows':rows,'source_shape_surrogate_before':energy}


class EdgeEnvelope:
    """Linearized length envelope with a feasible unchanged checkpoint.

No source-valid edge may newly cross the existing 0.2/5 stretch limits.
Already-flagged edges are allowed to retain their checkpoint length. The
linearization is not a nonlinear guarantee; retessellated audit still decides.
"""
    def __init__(self,source,origin,edges):
        self.edges=np.asarray(edges,int)
        self.source_length=np.linalg.norm(source[self.edges[:,1]]-source[self.edges[:,0]],axis=1)
        old=np.linalg.norm(origin[self.edges[:,1]]-origin[self.edges[:,0]],axis=1)
        self.low=np.minimum(.2001*self.source_length,old)
        self.high=np.maximum(4.999*self.source_length,old)
    def __call__(self,x,roi,index):
        import scipy.sparse as sp
        active=np.any(index[self.edges]>=0,axis=1)&(self.source_length>1e-8)
        e=self.edges[active];d=x[e[:,1]]-x[e[:,0]];length=np.linalg.norm(d,axis=1)
        normal=d/np.maximum(length[:,None],1e-20);m=len(roi)*3
        rows=[];cols=[];values=[]
        for side,sign in ((0,-1),(1,1)):
            use=index[e[:,side]]>=0;rr=np.flatnonzero(use)
            rows.extend(np.repeat(rr,3));cols.extend((index[e[use,side,None]]*3+np.arange(3)).ravel());values.extend((sign*normal[use]).ravel())
        G=sp.coo_matrix((values,(rows,cols)),shape=(len(e),m)).tocsr()
        return G,(self.low[active]-length)*1000,(self.high[active]-length)*1000,{'edge_envelope_rows':len(e)}


def shape_metrics(reference,current,triangles,faces=None):
    """Measure source-relative metric and rotation-invariant local shape error."""
    q=np.asarray(reference,float);x=np.asarray(current,float);e,w,E,L=differential_system(q,triangles)
    lengths=np.linalg.norm(q[e[:,1]]-q[e[:,0]],axis=1);valid=lengths>1e-6
    stretch=np.linalg.norm(x[e[:,1]]-x[e[:,0]],axis=1)[valid]/lengths[valid]
    R=local_rotations(q,x,e,w);desired=np.einsum('vi,vij->vj',L@q,R)
    error=np.linalg.norm(L@x-desired,axis=1)*1000
    return {'edge_abs_log_stretch_p95':float(np.percentile(abs(np.log(np.maximum(stretch,1e-12))),95)),
            'edge_abs_log_stretch_rms':float(np.sqrt(np.mean(np.log(np.maximum(stretch,1e-12))**2))),
            'differential_error_mm_p95':float(np.percentile(error,95)),
            'differential_error_mm_rms':float(np.sqrt(np.mean(error**2)))}
