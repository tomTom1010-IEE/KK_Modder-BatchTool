"""Source-verified symmetry, separate from anatomy naming and fitting fields.

The plane is supplied by the rest-pose/body reference, never fitted to damaged
garment points. Reflection pairs must be reciprocal and preserve polygon edges.
Paired positions alone do not constrain signed width or an authored section.
"""
import numpy as np
from scipy.spatial import cKDTree

def reflect(p,origin,normal):
    n=np.array(normal,float,copy=True);n/=np.linalg.norm(n)
    return p-2*np.outer((p-origin)@n,n)

def recognize(points,faces,ids,origin=(0,0,0),normal=(1,0,0),tolerance=1e-6):
    p=np.asarray(points);ids=np.asarray(ids,int);dist,index=cKDTree(p[ids]).query(reflect(p[ids],origin,normal))
    if dist.max()>tolerance or not np.array_equal(index[index],np.arange(len(ids))):
        raise ValueError('Source reflection is not a unique reciprocal match')
    lookup=dict(zip(ids,ids[index]));edges=set()
    for face in faces:
        if all(i in lookup for i in face):
            edges.update(tuple(sorted((face[j],face[(j+1)%len(face)]))) for j in range(len(face)))
    mirrored={tuple(sorted((lookup[a],lookup[b]))) for a,b in edges}
    if edges!=mirrored:raise ValueError('Source reflection does not preserve mesh edge topology')
    n=np.array(normal,float,copy=True);n/=np.linalg.norm(n);side=(p-origin)@n
    pairs=np.array([(i,lookup[i]) for i in ids if side[i]<-tolerance],int).reshape(-1,2)
    center=np.array([i for i in ids if abs(side[i])<=tolerance],int)
    if len(pairs)*2+len(center)!=len(ids):raise ValueError('Incomplete plane classification')
    return pairs,center,dict(vertices=len(ids),pairs=len(pairs),center_vertices=len(center),source_mirror_max_mm=float(dist.max()*1000),topology_preserved=True,tolerance_mm=tolerance*1000)

def detect_midline_strips(points,faces,tolerance=1e-6):
    """Conservative discovery in an explicitly normalized sagittal-X frame."""
    import scipy.sparse as sp
    from scipy.sparse.csgraph import connected_components
    edges=np.array(sorted({tuple(sorted((f[k],f[(k+1)%len(f)]))) for f in faces for k in range(len(f))}),int)
    _,labels=connected_components(sp.coo_matrix((np.ones(len(edges)),(edges[:,0],edges[:,1])),shape=(len(points),len(points))),directed=False)
    accepted=[];rejected=[]
    for component in np.unique(labels):
        ids=np.flatnonzero(labels==component);p=points[ids];span=np.ptp(p,axis=0);reason=None
        if len(ids)<12:reason='TOO_SMALL'
        elif span[0]<=tolerance or max(span[1:])<10*span[0]:reason='NOT_A_NARROW_STRIP'
        elif abs(float(p[:,0].mean()))>span[0]*.05:reason='NOT_SOURCE_CENTERED'
        if reason is None:
            try:
                pairs,center,proof=recognize(points,faces,ids,tolerance=tolerance)
                groups,_,_=section_model(points,points,ids,pairs)
                station={int(v):k for k,g in enumerate(groups) for v in g}
                links={tuple(sorted((station[int(a)],station[int(b)]))) for a,b in edges if int(a) in station and int(b) in station and station[int(a)]!=station[int(b)]}
                if links!={(k,k+1) for k in range(len(groups)-1)}:raise ValueError('Sections do not form an unbranched source path')
            except ValueError as exc:reason=str(exc)
        if reason:rejected.append(dict(component=int(component),vertices=len(ids),reason=reason))
        else:accepted.append(dict(component=int(component),ids=ids.tolist(),**proof))
    return accepted,rejected

def metrics(points,pairs,center,normal=(1,0,0),origin=(0,0,0)):
    n=np.array(normal,float,copy=True);n/=np.linalg.norm(n);a,b=points[pairs[:,0]],points[pairs[:,1]];v=b-a;mid=(a+b)*.5
    w=v@n;cross=v-w[:,None]*n;angle=np.rad2deg(np.arctan2(np.linalg.norm(cross,axis=1),w))
    reflected=reflect(a,np.asarray(origin),n)
    return dict(center_offset_max_mm=float(np.max(np.abs((mid-origin)@n))*1000),
       center_offset_rms_mm=float(np.sqrt(np.mean(((mid-origin)@n)**2))*1000),
       mirror_error_max_mm=float(np.linalg.norm(b-reflected,axis=1).max()*1000),
       reversed_pairs=int((w<=0).sum()),pair_roll_p95_deg=float(np.percentile(angle,95)),pair_roll_max_deg=float(angle.max()),
       signed_width_min_mm=float(w.min()*1000),signed_width_median_mm=float(np.median(w)*1000))

def pair_projection(points,pairs,center,origin=(0,0,0),normal=(1,0,0)):
    out=points.copy();a,b=pairs.T
    out[a]=(points[a]+reflect(points[b],np.asarray(origin),normal))*.5
    out[b]=reflect(out[a],np.asarray(origin),normal)
    n=np.array(normal,float,copy=True);n/=np.linalg.norm(n)
    out[center]-=np.outer((out[center]-origin)@n,n)
    return out

def section_model(source,reference,ids,pairs):
    """Ordered narrow strip stations from separated source cross-section rings.

    This representation is admitted only for a long, unbranched, near-midline
    component. If station separation/shape checks fail the caller must decline.
    It is not a whole-garment symmetrizer and does not invent semantic midlines.
    """
    ids=np.asarray(ids);p=source[ids];n=np.array([1.,0.,0.]);pc=p-p.mean(0);pc[:,0]=0
    _,_,v=np.linalg.svd(pc,full_matrices=False);axis=v[0]
    if axis[2]<0:axis=-axis
    width=np.median(source[pairs[:,1],0]-source[pairs[:,0],0]);long=pc@axis
    order=np.argsort(long);cuts=np.flatnonzero(np.diff(long[order])>width*.6)+1
    groups=[ids[g] for g in np.split(order,cuts)]
    if len(groups)<4 or min(len(g) for g in groups)<4:raise ValueError('Source lacks reliable section stations')
    lookup={int(v):j for j,g in enumerate(groups) for v in g}
    if any(lookup[int(a)]!=lookup[int(b)] for a,b in pairs):raise ValueError('Mirror pairs cross station boundaries')
    centers=np.array([reference[g].mean(0) for g in groups]);centers[:,0]=0
    q=pair_projection(reference,pairs,np.array([],int));offsets=[q[g]-centers[k] for k,g in enumerate(groups)]
    return groups,centers,offsets

def reconstruct_sections(points,groups,reference_centers,offsets,centers=None):
    out=points.copy()
    c=np.array([points[g].mean(0) for g in groups]) if centers is None else np.asarray(centers).copy();c[:,0]=0
    def tangent(z):
        t=np.gradient(z,axis=0);t[:,0]=0;return t/np.maximum(np.linalg.norm(t,axis=1)[:,None],1e-30)
    a=tangent(reference_centers);b=tangent(c)
    angle=np.arctan2(a[:,1]*b[:,2]-a[:,2]*b[:,1],np.sum(a*b,axis=1))
    for j,g in enumerate(groups):
        co,si=np.cos(angle[j]),np.sin(angle[j]);r=np.array([[1,0,0],[0,co,-si],[0,si,co]])
        out[g]=c[j]+offsets[j]@r.T
    return out,c
