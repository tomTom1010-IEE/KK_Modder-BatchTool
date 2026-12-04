"""Localized low-frequency attraction proxies, independent of skeleton rules.

The original body is immutable and remains the collision surface. Explicit
geometric patches in a reusable profile define what detail may be suppressed.
Outer-annulus quadratic fitting preserves a local curved envelope; it is not a
semantic nipple detector or permission to smooth the entire chest.
"""
import numpy as np
from .garment_shape import validate_points


def suppress_patches(points, patches):
    p=validate_points(points);out=p.copy();reports=[];used=np.zeros(len(p),bool)
    for patch in patches:
        center=np.asarray(patch['center'],float);normal=np.asarray(patch['normal'],float)
        if center.shape!=(3,) or normal.shape!=(3,) or not np.isfinite(center).all() or not np.isfinite(normal).all() or np.linalg.norm(normal)<1e-9:raise ValueError('Invalid patch frame')
        normal=normal/np.linalg.norm(normal);radius=float(patch['radius']);inner=float(patch.get('inner_radius',radius*.55));max_depth=float(patch.get('max_depth',.006))
        if not 0<inner<radius or max_depth<=0:raise ValueError('Invalid patch radii')
        axis=np.eye(3)[np.argmin(abs(normal))];u=np.cross(normal,axis);u/=np.linalg.norm(u);v=np.cross(normal,u)
        d=p-center;uv=np.column_stack((d@u,d@v))/radius;z=d@normal;r=np.linalg.norm(uv,axis=1)
        local=(abs(z)<radius)&(r<1);annulus=local&(r>=inner/radius)
        if 'allowed' in patch:local&=np.asarray(patch['allowed'],bool);annulus&=np.asarray(patch['allowed'],bool)
        X=np.column_stack((np.ones(len(p)),uv,uv[:,0]**2,uv[:,0]*uv[:,1],uv[:,1]**2))
        if annulus.sum()<12 or np.linalg.matrix_rank(X[annulus])<6:raise ValueError('Insufficient curved-envelope support')
        fit=np.linalg.lstsq(X[annulus],z[annulus],rcond=None)[0]
        residual=z-X@fit
        taper=np.clip((1-r)/(1-inner/radius),0,1);taper=taper*taper*(3-2*taper)
        delta=-np.clip(residual,-max_depth,max_depth)*taper;delta[~local]=0
        if np.any(used&(abs(delta)>1e-12)):raise ValueError('Overlapping detail patches require an explicit combined fit')
        out+=delta[:,None]*normal;used|=abs(delta)>1e-12
        reports.append({'name':patch.get('name','patch'),'support_vertices':int(annulus.sum()),'changed_vertices':int(np.sum(abs(delta)>1e-12)),
            'max_displacement_mm':float(abs(delta).max()*1000),'annulus_residual_rms_mm':float(np.sqrt(np.mean(residual[annulus]**2))*1000),
            'center':center.tolist(),'normal':normal.tolist(),'radius':radius,'inner_radius':inner})
    return out,{'patches':reports,'original_unchanged':True,'collision_surface_must_remain_original':True}


def transfer_displacement(query, original, proxy, triangles):
    """Carry only the local proxy displacement to an associated cage surface."""
    from .garment_shape_contact import Surface,barycentric
    p=validate_points(original);s=validate_points(proxy);x=validate_points(query)
    if p.shape!=s.shape:raise ValueError('Proxy correspondence mismatch')
    surf=Surface(p,triangles);h,n,d,g,f=surf.query(x);ids=np.asarray(triangles)[f]
    bary=barycentric(h,p[ids]);delta=np.sum((s[ids]-p[ids])*bary[:,:,None],axis=1)
    return x+delta
