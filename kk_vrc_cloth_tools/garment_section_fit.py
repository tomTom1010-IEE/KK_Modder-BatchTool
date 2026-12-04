"""Experimental complete-section coordinates for early regional fitting.

Recognition belongs to source topology. This module receives reviewed sections;
it does not infer cloth/accessory semantics or use bone names. Ordinary vertices
retain the caller's regional field. Section vertices share translations and a
proper transported source profile, eliminating per-corner width/thickness drift.
"""
import numpy as np
from .garment_shape import validate_points


class SectionField:
    def __init__(self, reference, paths, *, midline_paths=()):
        self.q=validate_points(reference).copy()
        self.paths=[[np.asarray(g,int) for g in path] for path in paths]
        self.midline=set(midline_paths)
        ids=np.concatenate([g for path in self.paths for g in path])
        if len(np.unique(ids))!=len(ids) or np.any(ids<0) or np.any(ids>=len(self.q)):
            raise ValueError('Section indices must be disjoint and valid')
        if not self.midline.issubset(range(len(paths))):raise ValueError('Invalid midline path')
        self.ids=ids;self.records=[]
        for k,path in enumerate(self.paths):
            if len(path)<3 or min(map(len,path))<2:raise ValueError('Insufficient section samples')
            c=np.array([self.q[g].mean(0) for g in path])
            if np.linalg.norm(np.diff(c,axis=0),axis=1).min()<1e-8:raise ValueError('Collapsed source path')
            off=[self.q[g]-c[j] for j,g in enumerate(path)]
            if k in self.midline:
                # Admission requires separately verified source reflection.
                if abs(c[:,0]).max()>1e-4:raise ValueError('Midline requires canonical sagittal-X coordinates')
                c[:,0]=0
            self.records.append((c,off))

    def reconstruct(self, points, *, orientation_reference=None):
        """Transport clean profiles; orient first section from a clean predictor.

        Parallel transport preserves authored roll. End-to-end roll is taken
        from the predictor, not re-estimated from a damaged fitted end section.
        Predictor defaults to the source proportions reference.
        """
        from .garment_ribbons import _frames,_pair
        from .garment_symmetry import reconstruct_sections
        x=validate_points(points).copy();pred=self.q if orientation_reference is None else validate_points(orientation_reference)
        if pred.shape!=x.shape or x.shape!=self.q.shape:raise ValueError('Correspondence mismatch')
        for k,(path,(qc,offsets)) in enumerate(zip(self.paths,self.records)):
            if k in self.midline:
                x,_=reconstruct_sections(x,path,qc,offsets);continue
            c=np.array([x[g].mean(0) for g in path]);pc=np.array([pred[g].mean(0) for g in path])
            a,b=_pair(self.q[path[0]]);ae,be=_pair(self.q[path[-1]])
            fq=_frames(qc,self.q[path[0][b]]-self.q[path[0][a]])
            fp=_frames(pc,pred[path[0][b]]-pred[path[0][a]])
            fx=_frames(c,fp[0,1])
            wq=self.q[path[-1][be]]-self.q[path[-1][ae]]
            wp=pred[path[-1][be]]-pred[path[-1][ae]]
            aq=np.arctan2(wq@fq[-1,2],wq@fq[-1,1]);ap=np.arctan2(wp@fp[-1,2],wp@fp[-1,1])
            roll=np.arctan2(np.sin(ap-aq),np.cos(ap-aq))
            arc=np.r_[0,np.cumsum(np.linalg.norm(np.diff(qc,axis=0),axis=1))];arc/=arc[-1]
            for j,g in enumerate(path):
                f=fx[j].copy();angle=roll*arc[j]
                f[1]=fx[j,1]*np.cos(angle)+fx[j,2]*np.sin(angle);f[2]=np.cross(f[0],f[1])
                x[g]=c[j]+(offsets[j]@fq[j].T)@f
        return x

    def basis(self, base, *, movable=None, center_penalty=0.):
        """Wrap any linear regional basis without later per-vertex projection."""
        import scipy.sparse as sp
        n=len(self.q);allow=np.ones(n,bool) if movable is None else np.asarray(movable,bool)
        if allow.shape!=(n,):raise ValueError('Invalid movable mask')
        protected=np.zeros(n,bool);protected[self.ids]=True
        if not allow[self.ids].all():raise ValueError('A section cannot be partially movable')
        rows=[];cols=[];vals=[];j=0
        for k,path in enumerate(self.paths):
            for g in path:
                for axis in ([1,2] if k in self.midline else [0,1,2]):
                    rows.extend((g*3+axis).tolist());cols.extend([j]*len(g));vals.extend([1.]*len(g));j+=1
        S=sp.coo_matrix((vals,(rows,cols)),shape=(n*3,j)).tocsr()
        mask=sp.diags(np.repeat(allow&~protected,3).astype(float))
        def result(q,frames,stage,options):
            H,R=base(q,frames,stage,options);H=(mask@H).tocsr()
            use=np.flatnonzero(np.asarray(H.power(2).sum(0)).ravel()>1e-20)
            H=H[:,use];R=R.tocsr()[use][:,use]
            return sp.hstack((H,S),format='csr'),sp.block_diag((R,sp.eye(S.shape[1])*center_penalty),format='csr')
        return result

    def metrics(self, points):
        x=validate_points(points);errors=[];ratios=[]
        for path in self.paths:
            for g in path:
                a,b=np.triu_indices(len(g),1);old=np.linalg.norm(self.q[g[a]]-self.q[g[b]],axis=1);new=np.linalg.norm(x[g[a]]-x[g[b]],axis=1)
                use=old>1e-7;errors.extend(abs(new[use]-old[use])*1000);ratios.extend(new[use]/old[use])
        return {'paths':len(self.paths),'sections':sum(map(len,self.paths)),'protected_vertices':len(self.ids),
                'section_pair_error_max_mm':float(max(errors,default=0)),
                'section_pair_ratio_p01_p99':np.percentile(ratios,[1,99]).tolist() if ratios else []}


class SurfaceSectionField(SectionField):
    """Whole profiles transported relative to the corresponding body envelope.

    One frame per complete section avoids independent normal attraction of its
    corners. Normals constrain roll, while the section path supplies tangents.
    Source-relative authored roll is stored in the local profile coordinates.
    Tangent/normal degeneracy is rejected, never assigned an arbitrary frame.
    """
    def __init__(self, reference, paths, reference_surface, target_surface, regions):
        super().__init__(reference,paths)
        self.surface=target_surface;self.local=[];self.labels=[]
        regions=np.asarray(regions)
        for path,(c,off) in zip(self.paths,self.records):
            labels=np.array([np.unique(regions[g],return_counts=True)[0][np.argmax(np.unique(regions[g],return_counts=True)[1])] for g in path])
            _,normal,_,_,_=reference_surface.query(c,labels);F=self.frames(c,normal)
            self.local.append([o@f.T for o,f in zip(off,F)]);self.labels.append(labels)

    @staticmethod
    def frames(centers,normals):
        from .garment_ribbons import _tangents
        t=_tangents(centers);n=np.asarray(normals,float);w=np.cross(n,t);length=np.linalg.norm(w,axis=1)
        if length.min()<.15:raise ValueError('Surface-section frame tangent/normal ambiguity')
        w/=length[:,None];n=np.cross(t,w)
        return np.stack((t,w,n),axis=1)

    def reconstruct(self,points,*,orientation_reference=None):
        x=validate_points(points).copy()
        for path,labels,local in zip(self.paths,self.labels,self.local):
            c=np.array([x[g].mean(0) for g in path]);_,n,_,_,_=self.surface.query(c,labels);F=self.frames(c,n)
            for g,cc,o,f in zip(path,c,local,F):x[g]=cc+o@f
        return x
