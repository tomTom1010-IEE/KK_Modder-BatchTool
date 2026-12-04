"""Rigid complete-section tangent coordinates and exact retraction.

Translations and proper rotations are optimized together. Unlike a prescribed
body normal or frozen cage frame, local roll remains a solver variable. Midline
sections allow only in-plane centers and rotation about the plane normal.
"""
import numpy as np
from .garment_shape import validate_points


def tangent_basis(points, paths, *, midline_paths=(), rotation_scale=.005):
    import scipy.sparse as sp
    x=validate_points(points);rr=[];cc=[];vv=[];column=0
    if rotation_scale<=0:raise ValueError('Positive rotation scale required')
    for k,path in enumerate(paths):
        for group in path:
            g=np.asarray(group,int);offset=x[g]-x[g].mean(0)
            for axis in ([1,2] if k in midline_paths else [0,1,2]):
                rr.extend((g*3+axis).tolist());cc.extend([column]*len(g));vv.extend([1.]*len(g));column+=1
            for axis in ([0] if k in midline_paths else [0,1,2]):
                derivative=np.cross(np.eye(3)[axis],offset)/rotation_scale
                rr.extend((g[:,None]*3+np.arange(3)).ravel().tolist());cc.extend([column]*g.size*3);vv.extend(derivative.ravel().tolist());column+=1
    H=sp.coo_matrix((vv,(rr,cc)),shape=(x.size,column)).tocsr()
    return H,sp.csr_matrix((column,column))


def retract(previous, linear_proposal, paths, *, midline_paths=()):
    x=validate_points(previous);y=validate_points(linear_proposal).copy()
    if x.shape!=y.shape:raise ValueError('Correspondence mismatch')
    for k,path in enumerate(paths):
        for g in path:
            g=np.asarray(g,int);a=x[g]-x[g].mean(0);c=y[g].mean(0);b=y[g]-c
            if k in midline_paths:
                c[0]=0
                angle=np.arctan2(np.sum(a[:,1]*b[:,2]-a[:,2]*b[:,1]),np.sum(a[:,1]*b[:,1]+a[:,2]*b[:,2]))
                co,si=np.cos(angle),np.sin(angle);R=np.array([[1,0,0],[0,co,-si],[0,si,co]])
                y[g]=c+a@R.T
            else:
                u,s,vt=np.linalg.svd(a.T@b);fix=np.ones(3);fix[-1]=np.linalg.det(u@vt);R=(u*fix)@vt;y[g]=c+a@R
    return y


def correction_basis(points, roi, index, paths, *, midline_paths=()):
    """Assemble ordinary ROI coordinates and complete active section tangents."""
    import scipy.sparse as sp
    paths=[[np.asarray(g,int) for g in path] for path in paths]
    for path in paths:
        for g in path:
            if np.any(index[g]>=0) and not np.all(index[g]>=0):raise ValueError('Contact ROI cuts a protected section')
    active_paths=[];mid=[]
    for k,path in enumerate(paths):
        groups=[g for g in path if np.all(index[g]>=0)]
        if groups:
            if k in midline_paths:mid.append(len(active_paths))
            active_paths.append(groups)
    ids=np.concatenate([g for path in active_paths for g in path]) if active_paths else np.empty(0,int)
    ordinary=np.flatnonzero(~np.isin(roi,ids));cols=(ordinary[:,None]*3+np.arange(3)).ravel()
    H=sp.eye(len(roi)*3,format='csr')[:,cols]
    S,_=tangent_basis(points,active_paths,midline_paths=mid);S=S[(roi[:,None]*3+np.arange(3)).ravel()]
    return sp.hstack((H,S),format='csr')


def protected_regional_fit(reference, initial, triangles, frames, contact, field,
                           regional_basis, *, structure=None, options=None,
                           movable=None, progress=None):
    """Use complete sections before regional coarse/fine optimization.

    Non-section cloth shares the original regional parameterization, so support
    surfaces can move jointly. Every tangent solve retracts onto complete rigid
    sections. This is an experimental local solver, not a collision certificate;
    a full-geometry oracle must accept the final stored coordinates. Generic
    per-vertex continuation must not be appended to a protected result.
    """
    import scipy.sparse as sp
    from dataclasses import replace,asdict
    from .garment_shape import optimize,ShapeOptions
    q=validate_points(reference);x=field.reconstruct(initial)
    allow=np.ones(len(q),bool) if movable is None else np.asarray(movable,bool)
    if allow.shape!=(len(q),) or not allow[field.ids].all():raise ValueError('Invalid movable section domain')
    protected=np.zeros(len(q),bool);protected[field.ids]=True
    mask=sp.diags(np.repeat(allow&~protected,3).astype(float));o=options or ShapeOptions();history=[]
    for stage,count in [('coarse',o.coarse_iterations),('fine',o.fine_iterations)]:
        for iteration in range(count):
            def basis(_q,_frames,_stage,_o):
                H,R=regional_basis(_q,_frames,stage,_o);H=(mask@H).tocsr();use=np.flatnonzero(np.asarray(H.power(2).sum(0)).ravel()>1e-20);H=H[:,use];R=R.tocsr()[use][:,use]
                S,SR=tangent_basis(x,field.paths,midline_paths=field.midline)
                return sp.hstack((H,S),format='csr'),sp.block_diag((R,SR),format='csr')
            single=replace(o,coarse_iterations=1 if stage=='coarse' else 0,fine_iterations=1 if stage=='fine' else 0,contact_start_fraction=0.)
            secondary=stage=='fine' and iteration>=int(count*o.contact_start_fraction)
            linear,record=optimize(q,x,triangles,frames,contact,options=single,layers=secondary,self_contact=secondary,parameterization=basis,structure=structure,coordinate_origin=x)
            proposed=retract(x,linear,field.paths,midline_paths=field.midline)
            row=dict(record['history'][0],stage=stage,iteration=iteration+1,retracted_step=float(np.linalg.norm(proposed-x,axis=1).max()))
            x=proposed;history.append(row)
            if progress:progress(row)
    return x,{'method':'early rigid-section regional fitting','options':asdict(o),'history':history,'section_metrics':field.metrics(x),'collision_certified':False,'requires_full_geometry_acceptance':True,'generic_downstream_continuation_allowed':False}
