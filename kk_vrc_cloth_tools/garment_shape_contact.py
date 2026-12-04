"""Offline contact oracle for the experimental garment shape solver.

Body queries use exact closest triangles through trimesh/rtree. Self-contact
uses refreshed nonlocal vertex/triangle candidates and source-side orientation.
It is an optimization aid, not IPC, CCD, or a guarantee of collision freedom.
Independent Blender triangle/triangle checks include missed edge-edge contacts.
"""
import numpy as np
from .garment_shape import point_constraints, validate_points


def barycentric(points, triangles):
    a=triangles[:,1]-triangles[:,0]; b=triangles[:,2]-triangles[:,0]; d=points-triangles[:,0]
    aa=np.einsum('ij,ij->i',a,a);ab=np.einsum('ij,ij->i',a,b);bb=np.einsum('ij,ij->i',b,b)
    ad=np.einsum('ij,ij->i',a,d);bd=np.einsum('ij,ij->i',b,d)
    det=np.maximum(aa*bb-ab*ab,1e-30)
    u=(ad*bb-bd*ab)/det;v=(bd*aa-ad*ab)/det
    return np.stack((1-u-v,u,v),axis=1)


class Surface:
    def __init__(self,points,triangles,source_points=None,name='surface'):
        import trimesh
        self.points=validate_points(points);self.triangles=np.asarray(triangles,dtype=np.int64)
        self.source=self.points if source_points is None else validate_points(source_points)
        self.name=name
        self.mesh=trimesh.Trimesh(vertices=self.points,faces=self.triangles,process=False,validate=False)
        self.normals=np.asarray(self.mesh.face_normals)
        q=self.source[self.triangles];sn=np.cross(q[:,1]-q[:,0],q[:,2]-q[:,0])
        self.source_normals=sn/np.maximum(np.linalg.norm(sn,axis=1)[:,None],1e-20)
        # Build the spatial index once; later queries share it.
        _=self.mesh.triangles_tree

    def query(self,points,chunk=1024):
        import trimesh
        parts=[]
        for start in range(0,len(points),chunk):
            hit,d,ids=trimesh.proximity.closest_point(self.mesh,np.asarray(points[start:start+chunk]))
            parts.append((hit,d,ids))
        hit=np.concatenate([r[0] for r in parts]);distance=np.concatenate([r[1] for r in parts]);ids=np.concatenate([r[2] for r in parts])
        normal=self.normals[ids];signed=np.einsum('ij,ij->i',np.asarray(points)-hit,normal)
        return hit,normal,distance,signed,ids


class ShapeContact:
    def __init__(self,source,reference,triangles,source_body,target_body,*,inner_surfaces=(),close_range=.020,absolute_gap=None):
        self.source=validate_points(source);self.reference=validate_points(reference)
        self.triangles=np.asarray(triangles,dtype=np.int64);self.body=target_body;self.inner=list(inner_surfaces)
        self.n=len(source);self.absolute_gap=absolute_gap
        _,_,distance,signed,_=source_body.query(self.source)
        self.eligible=(distance<close_range)&(signed>-.003)
        ratio=np.linalg.norm(np.ptp(reference,axis=0))/max(np.linalg.norm(np.ptp(source,axis=0)),1e-12)
        self.wanted=np.maximum(signed*ratio,.001)
        if absolute_gap is not None:self.wanted[:]=absolute_gap
        self._self_ids=None
        from .garment_shape import edges_from_triangles
        edges=edges_from_triangles(triangles)
        self.neighbor=[{i} for i in range(self.n)]
        for a,b in edges:
            self.neighbor[a].add(int(b));self.neighbor[b].add(int(a))
        self.neighbor=[set().union(*(self.neighbor[j] for j in row)) for row in self.neighbor]
        self.calls=0

    def _self_candidates(self,x):
        from scipy.spatial import cKDTree
        import trimesh
        t=self.triangles;coords=x[t];centers=coords.mean(1)
        tree=cKDTree(centers);k=min(36,len(t))
        _,ids=tree.query(x,k=k,workers=1)
        if ids.ndim==1:ids=ids[:,None]
        vertices=[];faces=[]
        for i,row in enumerate(ids):
            good=[int(j) for j in row if not any(int(v) in self.neighbor[i] for v in t[j])]
            vertices.extend([i]*len(good));faces.extend(good)
        if not vertices:return np.zeros(0,int),np.zeros(0,int)
        vi=np.array(vertices);fi=np.array(faces)
        closest=trimesh.triangles.closest_point(coords[fi],x[vi])
        distances=np.linalg.norm(x[vi]-closest,axis=1)
        # Only nearby nonlocal surfaces enter the soft contact active set.
        good=distances<.006
        return vi[good],fi[good]

    def __call__(self,x,stage,iteration,options,layers,self_contact):
        import scipy.sparse as sp
        import trimesh
        o=options;n=self.n;blocks=[];values=[]
        def add(ids,normal,offset,weight,bary=None):
            a,b=point_constraints(ids,normal,offset,weight,n,bary)
            if a.shape[0]:blocks.append(a);values.append(b)
        hit,normal,distance,gap,face=self.body.query(x)
        penetrating=gap<o.minimum_gap
        fitting=self.eligible&~penetrating
        wanted=np.maximum(self.wanted,o.minimum_gap)
        ids=np.flatnonzero(penetrating|fitting)
        strength=np.where(penetrating[ids],o.collision_weight,o.fitting_weight)
        target=np.where(penetrating[ids],o.minimum_gap,wanted[ids])
        add(ids,normal[ids],np.einsum('ij,ij->i',hit[ids],normal[ids])+target,strength)
        # True face-interior samples contribute barycentric constraints. A
        # centroid-only test is not a triangle intersection test (see audit).
        samples=x[self.triangles].mean(1)
        ch,cn,_,cg,_=self.body.query(samples)
        bad=cg<o.minimum_gap*.6
        add(self.triangles[bad],cn[bad],np.einsum('ij,ij->i',ch[bad],cn[bad])+o.minimum_gap,
            np.full(int(bad.sum()),o.collision_weight*.4),np.full((int(bad.sum()),3),1/3))
        stats={'body_negative_vertices':int((gap<-.0001).sum()),'body_negative_centroids':int((cg<-.0001).sum()),
               'max_body_depth':float(max(0.,-gap.min())),'fit_vertices':int(self.eligible.sum()),
               'layer_constraints':0,'self_constraints':0,'source_ambiguous_contacts':0}
        if layers:
            for surface in self.inner:
                h,norm,d,g,ids=surface.query(x)
                bary=barycentric(h,surface.points[surface.triangles[ids]])
                old=(surface.source[surface.triangles[ids]]*bary[:,:,None]).sum(1)
                old_distance=np.linalg.norm(self.source-old,axis=1)
                old_gap=np.sum((self.source-old)*surface.source_normals[ids],axis=1)
                # Front/back ordering comes from corresponding SOURCE triangles,
                # never from whichever side a bad candidate currently occupies.
                valid=(old_gap>.00005)&(old_gap>old_distance*.15)
                clearance=np.minimum(.001,np.maximum(old_gap*.5,.00005))
                active=valid&(g<clearance)&(d<.025)&(old_distance<.10)
                stats['source_ambiguous_contacts']+=int(((d<.002)&~valid).sum())
                add(np.flatnonzero(active),norm[active],np.sum(h[active]*norm[active],axis=1)+clearance[active],
                    np.full(int(active.sum()),o.layer_weight))
                stats['layer_constraints']+=int(active.sum())
        if self_contact:
            if self._self_ids is None or self.calls%4==0:
                self._self_ids=self._self_candidates(x)
            vi,fi=self._self_ids
            if len(vi):
                ids=self.triangles[fi];coords=x[ids]
                h=trimesh.triangles.closest_point(coords,x[vi]);bary=barycentric(h,coords)
                normal=np.cross(coords[:,1]-coords[:,0],coords[:,2]-coords[:,0])
                normal/=np.maximum(np.linalg.norm(normal,axis=1)[:,None],1e-20)
                old=self.source[ids];on=np.cross(old[:,1]-old[:,0],old[:,2]-old[:,0])
                on/=np.maximum(np.linalg.norm(on,axis=1)[:,None],1e-20)
                old_anchor=np.sum(old*bary[:,:,None],axis=1)
                old_delta=self.source[vi]-old_anchor
                sg=np.sum(old_delta*on,axis=1);sign=np.sign(sg);normal*=sign[:,None]
                old_distance=np.linalg.norm(old_delta,axis=1)
                g=np.sum((x[vi]-h)*normal,axis=1)
                # Avoid treating almost coplanar neighbors on a curved cloth
                # panel as opposite sheets; preserve small authored thickness.
                valid=(abs(sg)>.00005)&(abs(sg)>old_distance*.5)&(old_distance<.03)
                clearance=np.minimum(.0003,np.maximum(abs(sg)*.25,.000025))
                active=valid&(g<clearance)&(np.linalg.norm(x[vi]-h,axis=1)<.006)
                stencils=np.column_stack((vi[active],ids[active]))
                coefficients=np.column_stack((np.ones(active.sum()),-bary[active]))
                degree=np.bincount(vi[active],minlength=n)
                strength=o.self_weight/np.maximum(degree[vi[active]],1)
                add(stencils,normal[active],clearance[active],strength,coefficients)
                stats['self_constraints']=int(active.sum())
                stats['source_ambiguous_contacts']+=int((~valid&(g<.0005)).sum())
        self.calls+=1
        return (sp.vstack(blocks,format='csr') if blocks else sp.csr_matrix((0,self.n*3)),
                np.concatenate(values) if values else np.zeros(0),stats)
