"""Experimental, geometry-only garment shape optimization (NumPy/SciPy).

The fitted cage is an INITIAL GUESS, not the shape-preservation reference.
A clean, proportion-aligned source supplies edge and differential coordinates.
Coarse residuals are represented on a garment-local grid; fine residuals live
on the original vertices. Local anatomical frames parameterize both stages.
Contact is supplied by a separate geometry oracle. Soft contact constraints do
not certify non-intersection; retessellated triangle validation is mandatory.
No animation bone, vertex group, weight budget, UV or polygon is written here.
"""
from dataclasses import dataclass, asdict
import time
import numpy as np


@dataclass(frozen=True)
class ShapeOptions:
    coarse_iterations: int = 18
    fine_iterations: int = 28
    grid_spacing: float = .025
    edge_weight: float = 2.
    differential_weight: float = 35.
    guide_weight: float = .02
    axial_weight: float = .8
    fitting_weight: float = 2.
    collision_weight: float = 60.
    layer_weight: float = 30.
    self_weight: float = 30.
    contact_start_fraction: float = .5
    minimum_gap: float = .001
    step_limit: float = .012
    cg_iterations: int = 180
    cg_tolerance: float = 2e-5


def _scipy():
    try:
        import scipy.sparse as sp
        from scipy.sparse.linalg import cg
    except ImportError as exc:
        raise RuntimeError('Garment shape experiments require SciPy in the offline runtime') from exc
    return sp, cg


def validate_points(points, name='points'):
    x = np.asarray(points, dtype=float)
    if x.ndim != 2 or x.shape[1] != 3 or not np.isfinite(x).all():
        raise ValueError(name + ' must contain finite N x 3 world coordinates')
    return x


def edges_from_triangles(triangles):
    t = np.asarray(triangles, dtype=np.int64)
    if t.ndim != 2 or t.shape[1] != 3:
        raise ValueError('Expected triangular calculation mesh')
    e = np.sort(np.vstack((t[:, [0, 1]], t[:, [1, 2]], t[:, [2, 0]])), axis=1)
    return np.unique(e[e[:, 0] != e[:, 1]], axis=0)


def anatomy_frames(points, model, regions=None):
    """Read-only virtual frames, independent of the garment's skinning groups."""
    p = validate_points(points)
    bones = model['bones']
    h = np.array([b['source_head'] for b in bones]); t = np.array([b['source_tail'] for b in bones])
    a = t-h; length2 = np.maximum(np.sum(a*a, axis=1), 1e-20)
    delta = p[:, None, :] - h
    u = np.clip(np.einsum('vbi,bi->vb', delta, a)/length2, 0., 1.)
    distance2 = np.sum((delta-u[:, :, None]*a)**2, axis=2)
    # Keep virtual torso ownership separate from nearby arm/leg branches.
    if regions is not None:
        regions = np.asarray(regions)
        if regions.shape != (len(p),):
            raise ValueError('One semantic region per point required')
        for label in np.unique(regions):
            if label in ('TORSO', 'CHEST_L', 'CHEST_R'):
                allowed = [b['name'] == 'TORSO' for b in bones]
            elif str(label).startswith('ARM_'):
                side = str(label)[-1]; allowed = [b['name'] in ('UPPER_ARM_'+side, 'LOWER_ARM_'+side, 'CLAVICLE_'+side) for b in bones]
            elif str(label).startswith('LEG_'):
                side = str(label)[-1]; allowed = [b['name'] in ('UPPER_LEG_'+side, 'LOWER_LEG_'+side, 'FOOT_'+side) for b in bones]
            elif str(label).startswith('HAND_'):
                allowed = [b['name'] == 'HAND_'+str(label)[-1] for b in bones]
            elif str(label).startswith('DIGIT_'):
                _, digit, side = str(label).split('_'); allowed = [b['name'].startswith(digit+'_') and b['name'].endswith('_'+side) for b in bones]
            else:
                continue
            if any(allowed):
                distance2[np.ix_(np.asarray(regions)==label, ~np.asarray(allowed))] = np.inf
    ids = np.argmin(distance2, axis=1)
    frames = []
    for b in bones:
        axis = np.asarray(b['target_tail'],dtype=float)-b['target_head']; axis /= np.linalg.norm(axis)
        auxiliary = np.eye(3)[np.argmin(abs(axis))]
        normal = auxiliary-axis*np.dot(axis, auxiliary); normal /= np.linalg.norm(normal)
        frames.append(np.stack((normal, np.cross(axis, normal), axis), axis=1))
    return np.asarray(frames)[ids], ids


def residual_basis(points, frames, spacing=None):
    """Trilinear coarse garment residuals or original-vertex fine residuals.

Frames rotate optimization variables only, never the source mesh. Spatial
coarse coupling preserves nearby thickness layers; full vertex freedoms return
in the fine stage. Result topology is unchanged at both resolutions.
"""
    sp, _ = _scipy(); p = validate_points(points); n = len(p)
    if spacing is None:
        scalar = sp.eye(n, format='csr'); node_frames = frames
    else:
        if spacing <= 0: raise ValueError('Positive residual grid spacing required')
        u = (p-p.min(0))/spacing; cell = np.floor(u).astype(np.int64); f = u-cell
        corners = np.array([(i,j,k) for i in (0,1) for j in (0,1) for k in (0,1)])
        coords = cell[:,None,:]+corners
        nodes, inverse = np.unique(coords.reshape(-1,3), axis=0, return_inverse=True)
        weights = np.prod(np.where(corners[None,:,:] != 0, f[:,None,:], 1-f[:,None,:]), axis=2)
        scalar = sp.coo_matrix((weights.ravel(), (np.repeat(np.arange(n),8), inverse)), shape=(n,len(nodes))).tocsr()
        # Frame of the strongest contributing vertex, avoiding averaged rotations.
        order = np.argsort(weights.ravel(), kind='stable')
        owners = np.zeros(len(nodes), dtype=int); owners[inverse[order]] = np.repeat(np.arange(n),8)[order]
        node_frames = frames[owners]
    m = scalar.shape[1]
    rows = np.repeat(np.arange(m)*3,9)+np.tile(np.repeat(np.arange(3),3),m)
    cols = np.repeat(np.arange(m)*3,9)+np.tile(np.tile(np.arange(3),3),m)
    rotation = sp.coo_matrix((node_frames.reshape(-1), (rows,cols)),shape=(m*3,m*3)).tocsr()
    return (sp.kron(scalar,sp.eye(3),format='csr')@rotation).tocsr()


def differential_system(reference, triangles, seam_tolerance=2e-6):
    sp, _ = _scipy(); q = validate_points(reference); n = len(q)
    edges = edges_from_triangles(triangles)
    # Coincident source seam vertices share motion without merging mesh topology.
    from scipy.spatial import cKDTree
    seam = cKDTree(q).query_pairs(seam_tolerance,output_type='ndarray')
    if len(seam): edges = np.unique(np.vstack((edges,seam)),axis=0)
    lengths = np.linalg.norm(q[edges[:,1]]-q[edges[:,0]],axis=1)
    # Uniform positive weights avoid negative cotangents at thin authored folds.
    weights = np.ones(len(edges)); weights[lengths < seam_tolerance] = 4.
    E = sp.coo_matrix((np.tile([-1.,1.],len(edges)),
                       (np.repeat(np.arange(len(edges)),2),edges.ravel())),shape=(len(edges),n)).tocsr()
    adjacency = sp.coo_matrix((np.ones(len(edges)*2),(edges.ravel(),edges[:,::-1].ravel())),shape=(n,n)).tocsr()
    degree = np.asarray(adjacency.sum(axis=1)).ravel()
    L = sp.eye(n,format='csr')-sp.diags(1/np.maximum(degree,1))@adjacency
    L[degree==0] = 0
    return edges,weights,E,L


def local_rotations(reference, current, edges, weights):
    n = len(reference); a,b = edges.T
    old = reference[b]-reference[a]; new = current[b]-current[a]
    values = weights[:,None,None]*old[:,:,None]*new[:,None,:]
    covariance = np.zeros((n,3,3))
    np.add.at(covariance,a,values); np.add.at(covariance,b,values)
    # Tiny identity regularizes vertices with collinear incident edges.
    covariance += np.eye(3)[None,:,:]*1e-15
    u,_,vt = np.linalg.svd(covariance)
    repair = np.ones((n,3)); repair[:,-1] = np.linalg.det(u@vt)
    return (u*repair[:,None,:])@vt


def point_constraints(indices, normals, offsets, weights, count, barycentric=None):
    """A x ~= b planes, including face-interior or nonlocal contact stencils."""
    sp,_ = _scipy()
    ids = np.asarray(indices,dtype=np.int64)
    if ids.ndim == 1: ids=ids[:,None]
    normals = np.asarray(normals,float); offsets=np.asarray(offsets,float); weights=np.asarray(weights,float)
    if not len(ids): return sp.csr_matrix((0,count*3)),np.zeros(0)
    bary = np.ones(ids.shape) if barycentric is None else np.asarray(barycentric,float)
    if ids.shape != bary.shape or np.any(weights<0):raise ValueError('Invalid contact stencil')
    scale = np.sqrt(weights)
    values = bary[:,:,None]*normals[:,None,:]*scale[:,None,None]
    row = np.repeat(np.arange(len(ids)),ids.shape[1]*3)
    col = (ids[:,:,None]*3+np.arange(3)).ravel()
    A = sp.coo_matrix((values.ravel(),(row,col)),shape=(len(ids),count*3)).tocsr()
    return A,offsets*scale


def optimize(reference, initial, triangles, frames, contact, *, options=None, layers=False, self_contact=False, progress=None,
             parameterization=None, structure=None, coordinate_origin=None):
    """Local/global shape fitting with explicit coarse and fine stages.

contact(x, stage, iteration, options, layers, self_contact) returns (A,b,stats)
for weighted plane constraints. The oracle is allowed to update correspondences;
convergence of this alternating objective is not a collision certificate.
"""
    sp,cg = _scipy(); o=options or ShapeOptions(); start=time.perf_counter()
    q=validate_points(reference,'reference'); x=validate_points(initial,'initial').copy(); n=len(q)
    if x.shape != q.shape or np.asarray(frames).shape != (n,3,3):raise ValueError('Reference/frame dimensions differ')
    # A local refinement may freeze rows outside its DOF support at the
    # current candidate, without using that candidate as its shape reference.
    origin=q if coordinate_origin is None else validate_points(coordinate_origin,'coordinate_origin')
    if origin.shape!=q.shape:raise ValueError('Coordinate origin/reference dimensions differ')
    if min(o.edge_weight,o.differential_weight,o.guide_weight,o.axial_weight)<0 or o.guide_weight==0:raise ValueError('Positive guide and nonnegative shape weights required')
    edges,w,E,L=differential_system(q,triangles)
    K=o.edge_weight*(E.T@sp.diags(w)@E)+o.differential_weight*(L.T@L)+o.guide_weight*sp.eye(n)
    K3=sp.kron(K,sp.eye(3),format='csr')
    axis=frames[:,:,2]
    axial,axial_rhs=point_constraints(np.arange(n),axis,np.sum(q*axis,axis=1),np.full(n,o.axial_weight),n)
    base=K3+axial.T@axial
    old_edges=q[edges[:,1]]-q[edges[:,0]]; old_lap=L@q
    history=[]
    for stage,iterations,spacing in [('coarse',o.coarse_iterations,o.grid_spacing),('fine',o.fine_iterations,None)]:
        if iterations<=0:continue
        if parameterization is None:
            H=residual_basis(q,frames,spacing)
            regularizer=sp.csr_matrix((H.shape[1],H.shape[1]))
        else:
            H,regularizer=parameterization(q,frames,stage,o)
            if H.shape[0]!=n*3 or regularizer.shape!=(H.shape[1],H.shape[1]):
                raise ValueError('Invalid regional parameterization dimensions')
        # Least-squares projection of the SAME cage candidate into the coarse basis.
        gram=(H.T@H).tocsr()+regularizer+sp.eye(H.shape[1])*1e-8
        jac=1/np.maximum(gram.diagonal(),1e-12)
        u,_=cg(gram,H.T@(x-origin).ravel(),M=sp.diags(jac),rtol=1e-7,maxiter=250)
        x=origin+(H@u).reshape(n,3)
        reduced_base=(H.T@base@H).tocsr()+regularizer
        for it in range(iterations):
            tick=time.perf_counter()
            rotations=local_rotations(q,x,edges,w)
            edge_rot=(rotations[edges[:,0]]+rotations[edges[:,1]])*.5
            wanted_edges=np.einsum('vi,vij->vj',old_edges,edge_rot)
            wanted_lap=np.einsum('vi,vij->vj',old_lap,rotations)
            shape_rhs=(o.edge_weight*(E.T@(w[:,None]*wanted_edges))+o.differential_weight*(L.T@wanted_lap)+o.guide_weight*q).ravel()
            rhs=shape_rhs+axial.T@axial_rhs-base@origin.ravel()
            # Restore a severely distorted cage before asking it to preserve
            # nonlocal contact ordering. Early self constraints can lock folds in.
            secondary_contact = stage == 'fine' and it >= int(iterations*o.contact_start_fraction)
            A,b,stats=contact(x,stage,it,o,layers and secondary_contact,self_contact and secondary_contact)
            if structure is not None:
                sa,sb,ss=structure(x,rotations,stage,it)
                A=sp.vstack((A,sa),format='csr');b=np.concatenate((b,sb));stats.update(ss)
            AH=A@H
            reduced=(reduced_base+AH.T@AH).tocsr()
            rhs=H.T@rhs+AH.T@(b-A@origin.ravel())
            diagonal=np.maximum(reduced.diagonal(),1e-12)
            candidate_u,info=cg(reduced,rhs,x0=u,M=sp.diags(1/diagonal),rtol=o.cg_tolerance,maxiter=o.cg_iterations)
            proposed=origin+(H@candidate_u).reshape(n,3)
            delta=proposed-x
            maxstep=float(np.linalg.norm(delta,axis=1).max())
            # A global step fraction keeps every coupled/coarse displacement in its
            # parameter space; per-vertex clamping would break the representation.
            fraction=min(1.,o.step_limit/max(maxstep,1e-20))
            u += fraction*(candidate_u-u); x=origin+(H@u).reshape(n,3)
            if not np.isfinite(x).all():raise FloatingPointError('Non-finite shape solve')
            item={'stage':stage,'iteration':it+1,'degrees_of_freedom':int(H.shape[1]),'cg_info':int(info),
                  'max_step':maxstep*fraction,'seconds':time.perf_counter()-tick,
                  'secondary_contact_enabled':bool(secondary_contact and (layers or self_contact)),**stats}
            history.append(item)
            if progress:progress(item)
    return x,{'method':'anatomical-local residual shape optimization','options':asdict(o),
              'regional_parameterization':parameterization is not None,'structural_constraints':structure is not None,
              'layers':bool(layers),'self_contact':bool(self_contact),'history':history,
              'seconds':time.perf_counter()-start,'collision_certified':False,'status':'EXPERIMENTAL_REVIEW_REQUIRED',
              'vertices':n,'topology_changed':False,'skinning_weights_changed':False}
