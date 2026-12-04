"""Bounded experimental continuation and coupled contact correction.

World positions are metres; the local contact QP solves millimetre increments.
Actual retessellated geometry is supplied by an external oracle. Discrete
acceptance checks and slack penalties do NOT constitute IPC/CCD guarantees.
Original topology, weights and other asset data are not modified here.
"""
from dataclasses import dataclass, asdict
import time
import numpy as np
from .garment_shape import (differential_system, local_rotations, point_constraints,
                            validate_points, ShapeOptions)


@dataclass(frozen=True)
class ContinuationOptions:
    iterations: int = 24
    step_limit: float = .004
    total_limit: float = .012
    step_tolerance: float = .0001
    relative_tolerance: float = 1e-4
    stable_iterations: int = 3


def adaptive_continue(reference, initial, triangles, frames, contact,
                      parameterization, structure, *, options=None, progress=None):
    """Continue without projecting/reinitializing a previously fitted mesh.

Regularization penalizes the continuation increment. Line search measures the
current frozen local/global quadratic only; moving correspondences mean that
this is not a global nonlinear energy or collision certificate.
"""
    import scipy.sparse as sp
    from scipy.sparse.linalg import cg
    o=options or ContinuationOptions();s=ShapeOptions()
    q=validate_points(reference);origin=validate_points(initial).copy();x=origin.copy();n=len(x)
    edges,w,E,L=differential_system(q,triangles)
    K=s.edge_weight*(E.T@sp.diags(w)@E)+s.differential_weight*(L.T@L)+s.guide_weight*sp.eye(n)
    axis=frames[:,:,2]
    axial,arhs=point_constraints(np.arange(n),axis,np.sum(q*axis,axis=1),np.full(n,s.axial_weight),n)
    base=sp.kron(K,sp.eye(3),format='csr')+axial.T@axial
    H,reg=parameterization(q,frames,'fine',s);reduced_base=H.T@base@H+reg
    u=np.zeros(H.shape[1]);old_edges=q[edges[:,1]]-q[edges[:,0]];old_lap=L@q
    history=[];stable=0;reason='iteration_limit';start=time.perf_counter()
    for it in range(o.iterations):
        tick=time.perf_counter();R=local_rotations(q,x,edges,w)
        er=(R[edges[:,0]]+R[edges[:,1]])*.5
        we=np.einsum('vi,vij->vj',old_edges,er);wl=np.einsum('vi,vij->vj',old_lap,R)
        rhs=(s.edge_weight*(E.T@(w[:,None]*we))+s.differential_weight*(L.T@wl)+s.guide_weight*q).ravel()
        A,b,stats=contact(x,'fine',it,s,True,False)
        sa,sb,ss=structure(x,R,'fine',it);A=sp.vstack((A,sa),format='csr');b=np.r_[b,sb]
        AH=A@H;M=(reduced_base+AH.T@AH).tocsr()
        rhs=H.T@(rhs+axial.T@arhs-base@origin.ravel())+AH.T@(b-A@origin.ravel())
        v,info=cg(M,rhs,x0=u,M=sp.diags(1/np.maximum(M.diagonal(),1e-12)),rtol=s.cg_tolerance,maxiter=360)
        if info<0 or not np.isfinite(v).all():reason='linear_solve_failed';break
        du=v-u;dx=(H@du).reshape(n,3);length=float(np.linalg.norm(dx,axis=1).max())
        fraction=min(1.,o.step_limit/max(length,1e-20))
        energy=lambda z:float(.5*z@(M@z)-rhs@z)
        before=energy(u);accepted=False
        for _ in range(8):
            trial=u+fraction*du;proposal=origin+(H@trial).reshape(n,3)
            if (np.linalg.norm(proposal-origin,axis=1).max()<=o.total_limit and
                    energy(trial)<=before+1e-10*max(1.,abs(before))):
                accepted=True;break
            fraction*=.5
        if not accepted:reason='line_search_stagnation';break
        step=float(np.linalg.norm(proposal-x,axis=1).max());change=abs(energy(trial)-before)/max(abs(before),1e-12)
        x=proposal;u=trial;stable=stable+1 if step<o.step_tolerance and change<o.relative_tolerance and info==0 else 0
        row={'iteration':it+1,'cg_info':int(info),'max_step_mm':step*1000,'step_fraction':fraction,
             'frozen_quadratic_relative_change':change,'seconds':time.perf_counter()-tick,**stats,**ss}
        history.append(row)
        if progress:progress(row)
        if stable>=o.stable_iterations:reason='local_stationarity';break
    return x,{'options':asdict(o),'history':history,'stop_reason':reason,'seconds':time.perf_counter()-start,
              'collision_certified':False,'increment_origin':'frozen C0','max_displacement_mm':float(np.linalg.norm(x-origin,axis=1).max()*1000)}


def separating_axis(a,b):
    """Triangle SAT axis with greatest positive reference separation.

The returned direction points from b to a. None means no reliable source order.
"""
    a=np.asarray(a,float);b=np.asarray(b,float)
    ea=np.roll(a,-1,axis=0)-a;eb=np.roll(b,-1,axis=0)-b
    na=np.cross(ea[0],ea[1]);nb=np.cross(eb[0],eb[1])
    # Coplanar disjoint polygons also need in-plane edge normals. Every
    # admitted axis is independently checked by projection separation below.
    axes=np.vstack((na,nb,np.cross(ea[:,None,:],eb[None,:,:]).reshape(-1,3),
                    np.cross(na,ea),np.cross(nb,eb)))
    norm=np.linalg.norm(axes,axis=1);axes=axes[norm>1e-12]/norm[norm>1e-12,None]
    if not len(axes):return None
    pa=a@axes.T;pb=b@axes.T
    positive=pa.min(0)-pb.max(0);negative=pb.min(0)-pa.max(0)
    flip=negative>positive;g=np.maximum(positive,negative);i=int(np.argmax(g))
    if g[i]<1e-7:return None
    return axes[i]*(-1 if flip[i] else 1),float(g[i])


def transport_axis(axis, before_a,before_b,after_a,after_b):
    old=np.vstack((before_a-before_a.mean(0),before_b-before_b.mean(0)))
    new=np.vstack((after_a-after_a.mean(0),after_b-after_b.mean(0)))
    u,_,vt=np.linalg.svd(old.T@new+np.eye(3)*1e-18)
    fix=np.ones(3);fix[-1]=np.linalg.det(u@vt)
    return axis@((u*fix)@vt)


def connection_confidence(source, structure, radius):
    """Geometry-only confidence, not a claim that nearby pieces are sewn.

Short gaps and reciprocal component-pair support improve confidence; a lone
nearby vertex cannot establish an attachment. Existing thickness stencils stay
enabled. Garment names and skinning bones are never consulted.
"""
    ids=structure['indices'];coef=structure['coefficients'];kind=structure['kind']
    out=np.ones(len(ids));component=structure['component']
    connection=np.flatnonzero(kind==2)
    if not len(connection):return out
    pairs=np.column_stack((component[ids[connection,0]],component[ids[connection,1]]))
    counts={tuple(p):int(np.all(pairs==p,axis=1).sum()) for p in np.unique(pairs,axis=0)}
    gap=np.linalg.norm(np.sum(source[ids[connection]]*coef[connection,:,None],axis=1),axis=1)
    close=np.clip(1-gap/np.maximum(.025*np.asarray(radius)[ids[connection,0]],1e-9),0,1)
    support=np.array([min(counts[tuple(p)],counts.get(tuple(p[::-1]),0)) for p in pairs])
    out[connection]=close*np.clip(support/8.,0,1)
    return out


@dataclass(frozen=True)
class CorrectionOptions:
    iterations: int = 12
    trust_mm: float = 2.
    total_mm: float = 8.
    clearance_mm: float = .1
    body_clearance_mm: float = .3
    smooth_weight: float = 8.
    thickness_weight: float = 50.
    connection_weight: float = 30.
    body_slack_weight: float = 1e5
    cloth_slack_weight: float = 1e4
    roi_rings: int = 3
    qp_iterations: int = 4000
    qp_seconds: float = 30.
    source_order_first: bool = False


def geometry_nonregression(old,new):
    """Reject trading new cloth penetration for body/shape damage."""
    return (all(new[k]<=old[k] for k in ('body_crossings','body_inside_vertices','collapsed_triangles','extreme_stretch_edges'))
            and new['new_self_polygon_pairs']+new['new_layer_polygon_pairs'] <= old['new_self_polygon_pairs']+old['new_layer_polygon_pairs'])


def correction_step(x,reference,source,edges,dynamic,contacts,body_contacts,structures,
                    origin,*,automatic=False,allowed_pairs=(),options=None,
                    objective=None,active_seed=None,protection=None,coordinate_basis=None):
    """One coupled local slack-QP. Contact tuples are (a_ids,b_ids,kind,parts)."""
    import scipy.sparse as sp
    import osqp
    o=options or CorrectionOptions();x=validate_points(x);n=len(x)
    ids=[];normals=[];lower=[];weights=[];ambiguous=0
    permitted={tuple(sorted(v)) for v in allowed_pairs}
    for a,b,kind,pair in contacts:
        a=np.asarray(a,int);b=np.asarray(b,int)
        if kind==2 and not automatic and tuple(sorted(pair)) not in permitted:continue
        if kind==0:
            vb=x[b];normal=np.cross(vb[1]-vb[0],vb[2]-vb[0]);normal/=max(np.linalg.norm(normal),1e-20)
            separation=o.body_clearance_mm;w=o.body_slack_weight
        else:
            first,second=(source,reference) if o.source_order_first else (reference,source)
            order=separating_axis(first[a],first[b]);before=first
            if order is None:order=separating_axis(second[a],second[b]);before=second
            if order is None:ambiguous+=1;continue
            normal=transport_axis(order[0],before[a],before[b],x[a],x[b])
            separation=min(o.clearance_mm,order[1]*250.);w=o.cloth_slack_weight
        # All support vertex pairs are considered: this separates the entire
        # current triangle pair, including edge-edge intersections.
        for i in a:
            for j in b:
                deficit=separation-float((x[i]-x[j])@normal)*1000
                if deficit>-.01:
                    ids.append((int(i),int(j)));normals.append(normal);lower.append(deficit);weights.append(w)
    for i,hit,normal,gap in body_contacts:
        if gap<o.body_clearance_mm/1000:
            ids.append((int(i),-1));normals.append(normal)
            lower.append(o.body_clearance_mm-gap*1000);weights.append(o.body_slack_weight)
    if not ids and active_seed is None:return np.zeros_like(x),{'status':'no_resolvable_contacts','ambiguous':ambiguous}
    ids=np.asarray(ids,int).reshape(-1,2);normals=np.asarray(normals).reshape(-1,3);lower=np.asarray(lower);weights=np.asarray(weights)
    active=np.zeros(n,bool);active[np.unique(ids[ids>=0])]=True;active&=dynamic
    if active_seed is not None:
        active[np.asarray(active_seed,int)]=True;active&=dynamic
    for _ in range(o.roi_rings):
        e=edges[np.any(active[edges],axis=1)];active[e.ravel()]=True;active&=dynamic
    for sids,coef,kind,confidence in structures:
        use=np.any(active[sids],axis=1);active[sids[use].ravel()]=True;active&=dynamic
    roi=np.flatnonzero(active);index=np.full(n,-1,int);index[roi]=np.arange(len(roi));m=len(roi)*3
    if not m:return np.zeros_like(x),{'status':'fixed_contacts_only','ambiguous':ambiguous}
    use=np.any(active[np.maximum(ids,0)]&(ids>=0),axis=1)
    ids,normals,lower,weights=ids[use],normals[use],lower[use],weights[use];k=len(ids)
    rows=[];cols=[];values=[]
    for side,sign in ((0,1),(1,-1)):
        good=(ids[:,side]>=0)&active[np.maximum(ids[:,side],0)];r=np.flatnonzero(good)
        rows.extend(np.repeat(r,3));cols.extend((index[ids[good,side,None]]*3+np.arange(3)).ravel());values.extend((normals[good]*sign).ravel())
    C=sp.coo_matrix((values,(rows,cols)),shape=(k,m)).tocsr()
    er=edges[np.any(active[edges],axis=1)];row=np.repeat(np.arange(len(er)),2)
    local=index[er].ravel();valid=local>=0
    E=sp.coo_matrix((np.tile([-1.,1.],len(er))[valid],(row[valid],local[valid])),shape=(len(er),len(roi))).tocsr()
    P=sp.eye(m,format='csr')+o.smooth_weight*sp.kron(E.T@E,sp.eye(3),format='csr')
    # Coupled increment stencils preserve thickness/attachments while contact
    # moves either sheet. No side is globally immobilized to fix the other.
    for sids,coef,kind,confidence in structures:
        chosen=np.any(active[sids],axis=1);ss=sids[chosen];cc=coef[chosen]
        weight=np.where(kind[chosen]==1,o.thickness_weight,o.connection_weight)
        if automatic:weight=weight*confidence[chosen]
        local=index[ss].ravel();valid=local>=0;rr=np.repeat(np.arange(len(ss)),ss.shape[1])
        S=sp.coo_matrix(((cc*np.sqrt(weight[:,None])).ravel()[valid],(rr[valid],local[valid])),shape=(len(ss),len(roi))).tocsr()
        P+=sp.kron(S.T@S,sp.eye(3),format='csr')
    linear=np.zeros(m);extra_stats={}
    if objective is not None:
        extra,linear,extra_stats=objective(x,roi,index)
        if extra.shape!=(m,m) or linear.shape!=(m,):raise ValueError('Invalid joint objective dimensions')
        P=P+extra
    # Optional coherent section/rigid coordinates. Bounds and contact rows
    # stay in physical millimetres; do not clip individual vertex increments
    # after solving, which would destroy the supplied shared representation.
    B=sp.eye(m,format='csr') if coordinate_basis is None else coordinate_basis(x,roi,index).tocsr()
    if B.shape[0]!=m or B.shape[1]==0 or not np.isfinite(B.data).all():raise ValueError('Invalid correction coordinate basis')
    if coordinate_basis is not None:
        diagonal=np.asarray((B.T@P@B).diagonal())
        if np.any(diagonal<=0):raise ValueError('Unobservable correction coordinate')
        B=B@sp.diags(1/np.sqrt(diagonal))
    variables=B.shape[1]
    P=sp.block_diag((B.T@P@B,sp.diags(weights)),format='csc')*2
    linear=B.T@linear
    bounds_low=np.maximum(-o.trust_mm,-o.total_mm-(x[roi]-origin[roi]).ravel()*1000)
    bounds_high=np.minimum(o.trust_mm,o.total_mm-(x[roi]-origin[roi]).ravel()*1000)
    A=sp.vstack((sp.hstack((C@B,sp.eye(k))),sp.hstack((B,sp.csr_matrix((m,k)))),
                 sp.hstack((sp.csr_matrix((k,variables)),sp.eye(k)))),format='csc')
    l=np.r_[lower,bounds_low,np.zeros(k)];u=np.r_[np.full(k,np.inf),bounds_high,np.full(k,np.inf)]
    if protection is not None:
        G,lo,hi,ps=protection(x,roi,index)
        if G.shape[1]!=m:raise ValueError('Invalid protection dimensions')
        A=sp.vstack((A,sp.hstack((G@B,sp.csr_matrix((G.shape[0],k))))),format='csc');l=np.r_[l,lo];u=np.r_[u,hi];extra_stats.update(ps)
    solver=osqp.OSQP();solver.setup(P=P,q=np.r_[linear,np.zeros(k)],A=A,l=l,u=u,verbose=False,
        eps_abs=1e-4,eps_rel=1e-4,max_iter=o.qp_iterations,time_limit=o.qp_seconds,polishing=False)
    r=solver.solve(raise_error=False);delta=np.zeros_like(x)
    status={'status':r.info.status,'iterations':r.info.iter,'primal_residual':r.info.prim_res,
            'dual_residual':r.info.dual_res,'roi_vertices':len(roi),'constraint_rows':k,'ambiguous':ambiguous,**extra_stats}
    # Limited solves may still provide a useful finite proposal; the independent
    # geometry filter is mandatory and the status is never relabeled converged.
    if r.x is not None and np.isfinite(r.x).all():
        physical=np.asarray(B@r.x[:variables]).ravel()
        if coordinate_basis is None:physical=np.clip(physical,bounds_low,bounds_high)
        else:
            violation=float(max(np.max(bounds_low-physical),np.max(physical-bounds_high),0.))
            status['coordinate_bound_violation_mm']=violation;status['coordinate_variables']=variables
            if r.info.status_val not in (1,2,7,8):status['proposal_rejected']='INVALID_QP_STATUS';return delta,status
            # Scale the WHOLE coordinate displacement when a limited solve
            # slightly exceeds a bound. Individual clipping destroys sections.
            if np.any(bounds_low>1e-7) or np.any(bounds_high< -1e-7):
                status['proposal_rejected']='INFEASIBLE_INCREMENT_ORIGIN';return delta,status
            positive=physical>1e-12;negative=physical< -1e-12;fraction=1.
            if positive.any():fraction=min(fraction,float(np.min(bounds_high[positive]/physical[positive])))
            if negative.any():fraction=min(fraction,float(np.min(bounds_low[negative]/physical[negative])))
            fraction=max(0.,min(1.,fraction));physical*=fraction
            status['coherent_bound_scale']=fraction
        delta[roi]=physical.reshape(-1,3)/1000
        status['slack_mm_p95']=float(np.percentile(np.maximum(r.x[variables:],0),95)) if k else 0.;status['max_step_mm']=float(np.linalg.norm(delta,axis=1).max()*1000)
    return delta,status
