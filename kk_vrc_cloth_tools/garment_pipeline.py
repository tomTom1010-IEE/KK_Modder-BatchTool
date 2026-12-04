"""Experimental unified static garment fitting, with a frozen E3-based preset.

Entry point: run(job_json, output_directory, cache_directory, blender_executable).
Geometry profiles are separate from bone rules. No object names are interpreted
as garment classes. Originals, weights and topology are outside the write scope.

The preset consolidates the accepted numerical ingredients; it is not a claim
that the new end-to-end run reproduces the historical C/D/E experiment history.
Head attachments and held props must be explicitly kept outside this body-only
job until corresponding geometry/attachment profiles have been validated.
"""
from dataclasses import asdict
import json
import os
from pathlib import Path
import subprocess
import time
import numpy as np
from . import cage_density, cage_prealign
from . import garment_shape as shape, garment_shape_contact as contact
from . import garment_regions as regions, garment_contact_refine as refine
from . import garment_surface_objectives as surface
from .garment_pipeline_store import (ArrayCache, atomic_json, digest, load_bundle,
                                     implementation_signature)


def frozen_preset():
    return {'id': 'unified-e3-v1', 'version': 1,
            'cage': {'neighbors': 24, 'regularization': .03},
            'shape': asdict(shape.ShapeOptions(coarse_iterations=6, fine_iterations=20)),
            'region': asdict(regions.RegionOptions()),
            'continuation': asdict(refine.ContinuationOptions()),
            'correction': asdict(refine.CorrectionOptions(iterations=8)),
            'surface': asdict(surface.SurfaceOptions(membrane_weight=8, differential_weight=20)),
            'step_fractions': [1., .5, .25, .125],
            'appearance_F_disabled': True,
            'context': 'all admitted garments, source-order filtered, fixed per stage'}


class BlenderOracle:
    def __init__(self, executable, config, directory, source_cache):
        self.directory=Path(directory); self.directory.mkdir(parents=True, exist_ok=True)
        self.count=0
        path=self.directory/'oracle-job.json'; atomic_json(path,config)
        args=[str(executable),'--factory-startup','-b','--python-exit-code','1','--python',
              str(Path(__file__).with_name('garment_oracle_worker.py')),'--',str(path),str(source_cache)]
        self.process=subprocess.Popen(args,stdin=subprocess.PIPE,stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,text=True,encoding='utf-8',errors='replace',bufsize=1,
            creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        self.read()

    def read(self):
        while True:
            line=self.process.stdout.readline()
            if not line:raise RuntimeError('Blender geometry worker exited; see oracle.log')
            if line.startswith('@@CONTACT@@'):
                data=json.loads(line[len('@@CONTACT@@'):])
                if 'error' in data:raise RuntimeError(data['error'])
                return data
            with (self.directory/'oracle.log').open('a',encoding='utf-8') as f:f.write(line)

    def query(self,x,full=False,label='candidate'):
        self.count+=1
        source=self.directory/'query.npz'; output=self.directory/'contacts.npz'
        np.savez_compressed(source,points=x)
        self.process.stdin.write(json.dumps({'path':str(source),'output':str(output),'full':full})+'\n')
        self.process.stdin.flush(); self.read()
        report=json.loads(Path(str(output)+'.json').read_text(encoding='utf-8'))
        with np.load(output,allow_pickle=False) as d:arrays={k:d[k].copy() for k in d.files}
        print('AUDIT',label,json.dumps(report['totals']),round(report['seconds'],2),flush=True)
        return report,arrays

    def close(self):
        try:
            if self.process.poll() is None:
                self.process.stdin.write('{"quit":true}\n');self.process.stdin.flush()
                self.process.wait(timeout=30)
        finally:
            if self.process.poll() is None:self.process.terminate()
            self.process.stdin.close();self.process.stdout.close()


def joint_e3(x0,q,source,edges,dynamic,structures,parts,oracle,preset,*,progress=None):
    """The accepted E3 correction kernel, independent of any experiment paths."""
    x=x0.copy();report,data=oracle.query(x,label='E3 input')
    origin_report=report
    objective=surface.SurfaceObjective(q,parts,surface.SurfaceOptions(**preset['surface']))
    protection=surface.EdgeEnvelope(source,x0,edges)
    options=refine.CorrectionOptions(**preset['correction'])
    history=[];reason='iteration_limit';start=time.perf_counter()
    for iteration in range(options.iterations):
        triangles=list(zip(data['a'],data['b'],data['kind'],data['parts']))
        body=list(zip(data['body_ids'],data['body_hits'],data['body_normals'],data['body_gaps']))
        delta,status=refine.correction_step(x,q,source,edges,dynamic,triangles,body,structures,x0,
                    automatic=True,options=options,objective=objective,protection=protection)
        print('E3_QP',iteration+1,json.dumps(status),flush=True)
        if progress:progress(iteration,x,delta,status)
        attempts=[];accepted=False
        if np.linalg.norm(delta,axis=1).max()<1e-7:
            reason=status['status'];history.append({'iteration':iteration+1,'qp':status,'accepted':False,'attempts':[]});break
        for fraction in preset['step_fractions']:
            trial=x+delta*fraction;new,new_data=oracle.query(trial,label=f'E3 {iteration+1}/{fraction}')
            ok=refine.geometry_nonregression(report['totals'],new['totals'])
            attempts.append({'fraction':fraction,'accepted':ok,'totals':new['totals']})
            if ok:x=trial;report=new;data=new_data;accepted=True;break
        history.append({'iteration':iteration+1,'qp':status,'accepted':accepted,'attempts':attempts})
        if not accepted:reason='geometry_guard_stagnation';break
        if report['strict_contact_pass']:reason='tested_discrete_contacts_clear';break
    return x,{'history':history,'stop_reason':reason,'seconds':time.perf_counter()-start,
              'initial_audit':origin_report,'last_audit':report,'collision_certified':False,
              'options':preset,'max_displacement_mm':float(np.linalg.norm(x-x0,axis=1).max()*1000)}


def _read_npz(path):
    with np.load(path,allow_pickle=False) as data:return {k:data[k].copy() for k in data.files}


def run(job_path, output_directory, cache_directory, blender_executable, *, preset=None):
    """Run/checkpoint a complete static test; all parameters are frozen up front."""
    start=time.perf_counter();job_path=Path(job_path)
    cfg=json.loads(job_path.read_text(encoding='utf-8'))
    if cfg.get('schema')!='kkvrc.garment-fitting-job/1':raise ValueError('Unknown job schema')
    if cfg.get('foot_baseline')!='FLAT' or cfg.get('unit_meters')!=1:
        raise ValueError('Job must explicitly attest flat skeletal/world-metre normalization')
    out=Path(output_directory); out.mkdir(parents=True,exist_ok=True)
    for name in ('results','fields','reports','proposals'):(out/name).mkdir(exist_ok=True)
    preset=preset or frozen_preset(); atomic_json(out/'preset.json',preset)
    bundle=load_bundle(cfg['bundle_path']); profiles=bundle['profiles']
    cache=ArrayCache(Path(cache_directory)/'arrays')
    common={'profile':bundle['fingerprint'],'preset':preset,'implementation':implementation_signature()}
    atomic_json(out/'manifest.json',{'job':cfg,'common':common})
    maps,map_report=cache.get('cage-node-maps',{'profile':bundle['fingerprint'],
        'options':preset['cage'],'implementation':{k:common['implementation'][k] for k in ('cage_profiles','cage_field','cage_density')}},
        lambda: _node_maps(profiles,preset))
    items=[]
    for spec in cfg['items']:
        if spec.get('excluded'):raise ValueError('Excluded item in admitted fitting set')
        d=_read_npz(spec['source_path']); p=d['points'];tri=d['triangles']
        faces=json.loads(Path(spec['faces_path']).read_text(encoding='utf-8'))
        manifest={**common,'source':{k:digest(v) for k,v in d.items()},'polygons':digest(faces)}
        def prepare(d=d):
            q=cage_prealign.deform(d['points'],bundle['prealign'])
            initial,info,_=cage_density.deform(q,d['regions'],profiles['prealigned_cage'],
                profiles['target_cage'],profiles['reference_cage'],**preset['cage'],
                prepared_maps=(maps['maps'],map_report))
            return {'reference':q,'initial':initial},info
        prepared,info=cache.get('prealign-cage',manifest,prepare)
        item={**spec,'source':d,'faces':faces,**prepared,'manifest':manifest,'cage_report':info}
        items.append(item)
        _save_part(out,item,'Prealign',item['reference']);_save_part(out,item,'Cage',item['initial'])
    bd=bundle['source_body'];td=bundle['target_body'];model=bundle['prealign']
    source_owned=regions.OwnedSurface(bd['points'],bd['triangles'],bd['regions'])
    target_owned=regions.OwnedSurface(td['points'],td['triangles'],td['regions'])
    sb=contact.Surface(bd['points'],bd['triangles']);tb=contact.Surface(td['points'],td['triangles'])
    ropts=regions.RegionOptions(**preset['region']);sopts=shape.ShapeOptions(**preset['shape'])
    for it in items:
        def fields(it=it):
            d=it['source'];frames,bone_ids=shape.anatomy_frames(d['points'],model,d['regions'])
            f=regions.build_fit_field(d['points'],d['triangles'],source_owned,d['regions'],model,bone_ids,options=ropts)
            s=regions.source_structure(d['points'],it['reference'],d['triangles'],f['local_radius'],options=ropts)
            return {**{'field_'+k:v for k,v in f.items()},**{'struct_'+k:v for k,v in s.items()},'frames':frames},regions.field_summary(f,s)
        arrays,stats=cache.get('fit-structure-field',it['manifest'],fields)
        it['field']={k[6:]:v for k,v in arrays.items() if k.startswith('field_')}
        it['structure']={k[7:]:v for k,v in arrays.items() if k.startswith('struct_')}
        it['frames']=arrays['frames'];it['field_summary']=stats
        np.savez_compressed(out/'fields'/(it['id']+'.npz'),**arrays)
        print('FIELD',cfg['case_id'],it['name'],json.dumps(stats),flush=True)
    # Jacobi-style contexts: all fixed cage outputs in the regional stage, all
    # fixed regional outputs in continuation. No object-name-dependent schedule.
    for stage,key in (('Regional','initial'),('ContinueProposal','regional')):
        context=[regions.RadiusSurface(it[key],it['source']['triangles'],it['source']['points'],name=it['name']) for it in items]
        context_fingerprint=[digest(it[key]) for it in items]
        for index,it in enumerate(items):
            d=it['source'];q=it['reference'];x=it[key]
            c=regions.RegionalContact(d['points'],q,d['triangles'],sb,tb,field=it['field'],
                target_owned=target_owned,regions=d['regions'],inner_surfaces=[s for j,s in enumerate(context) if j!=index])
            basis=regions.RegionalBasis(it['field']['fit'],ropts)
            st=regions.StructureConstraints(q,it['structure'],ropts)
            print('START',cfg['case_id'],stage,it['name'],len(q),flush=True)
            def calculate():
                progress=lambda row:print('ITER',cfg['case_id'],stage,it['name'],json.dumps(row),flush=True)
                if stage=='Regional':
                    pts,record=shape.optimize(q,x,d['triangles'],it['frames'],c,options=sopts,
                        layers=True,self_contact=False,parameterization=basis,structure=st,progress=progress)
                else:
                    pts,record=refine.adaptive_continue(q,x,d['triangles'],it['frames'],c,basis,st,
                        options=refine.ContinuationOptions(**preset['continuation']),progress=progress)
                return {'points':pts},record
            pts,record=cache.get(stage,{**it['manifest'],'initial':digest(x),
                                        'contexts':context_fingerprint},calculate)
            it['regional' if stage=='Regional' else 'continued']=pts['points']
            _save_part(out,it,stage,pts['points'])
            atomic_json(out/'reports'/(it['id']+'-'+stage+'.json'),record)
            print('DONE',cfg['case_id'],stage,it['name'],flush=True)
    offset=0;edges=[];structures=[];parts=[]
    for it in items:
        n=len(it['source']['points']);it['start']=offset;it['end']=offset+n
        ids=np.arange(offset,offset+n);tri=it['source']['triangles'];parts.append((ids,tri))
        edges.append(shape.edges_from_triangles(tri)+offset)
        st=it['structure'];conf=refine.connection_confidence(it['source']['points'],st,it['field']['local_radius'])
        structures.append((st['indices']+offset,st['coefficients'],st['kind'],conf));offset+=n
    body=td['points'];dynamic=np.r_[np.ones(offset,bool),np.zeros(len(body),bool)];edges=np.vstack(edges)
    stack=lambda key:np.vstack([it[key] for it in items]+[body])
    q=stack('reference');source=np.vstack([it['source']['points'] for it in items]+[body])
    oracle_cfg={'case_id':cfg['case_id'],'items':cfg['items'],
                'body_path':str((Path(cfg['bundle_path']).parent/bundle['descriptor']['files']['target_body']['path']).resolve())}
    oracle=BlenderOracle(blender_executable,oracle_cfg,out/'oracle',Path(cache_directory)/'source-contacts')
    try:
        cage_audit,_=oracle.query(stack('initial'),label='Cage baseline')
        regional=stack('regional');audit,_=oracle.query(regional,label='Regional baseline')
        atomic_json(out/'reports'/'Cage-audit.json',cage_audit)
        atomic_json(out/'reports'/'Regional-audit.json',audit)
        delta=stack('continued')-regional;accepted=regional;attempts=[]
        for fraction in preset['step_fractions']:
            trial=regional+fraction*delta;new,_=oracle.query(trial,label='Continuation guard')
            ok=refine.geometry_nonregression(audit['totals'],new['totals'])
            attempts.append({'fraction':fraction,'accepted':ok,'totals':new['totals']})
            if ok:accepted=trial;break
        atomic_json(out/'reports'/'continuation-acceptance.json',{'attempts':attempts})
        def solve():
            def checkpoint(i,x,dx,status):
                np.savez_compressed(out/'proposals'/f'E3-{i+1:02d}.npz',origin=x,delta=dx)
            pts,record=joint_e3(accepted,q,source,edges,dynamic,structures,parts,oracle,preset,progress=checkpoint)
            return {'points':pts},record
        result,solve_report=cache.get('JointE3',{**common,'initial':digest(accepted),'reference':digest(q),
            'source':digest(source),'faces':[digest(it['faces']) for it in items],
            'fields':[digest(it['field']['local_radius']) for it in items],
            'structures':[{k:digest(v) for k,v in it['structure'].items()} for it in items]},solve)
        # Always audit float32 storage coordinates. Body stays at captured precision.
        final=result['points'].copy();final[:offset]=final[:offset].astype(np.float32).astype(float)
        final_audit,_=oracle.query(final,full=True,label='Stored-precision final')
        atomic_json(out/'reports'/'E3-solve.json',solve_report)
        atomic_json(out/'reports'/'E3-audit.json',final_audit)
        for it in items:
            sl=slice(it['start'],it['end'])
            _save_part(out,it,'Continued',accepted[sl]);_save_part(out,it,'E3',final[sl])
        summary={'case_id':cfg['case_id'],'preset':preset['id'],'seconds':time.perf_counter()-start,
                 'source_vertices':offset,'parts':{it['name']:it['field_summary'] for it in items},
                 'stages':{'Cage':cage_audit['totals'],'Regional':audit['totals'],'E3':final_audit['totals']},
                 'excluded':{it['name']:it['excluded'] for it in cfg.get('all_items',[]) if it.get('excluded')},
                 'strict_contact_pass':final_audit['strict_contact_pass'],'collision_certified':False,
                 'status':'REVIEW_REQUIRED','cache':cache.events,'geometry_queries':oracle.count}
        atomic_json(out/'summary.json',summary);return summary
    finally:oracle.close()


def _node_maps(profiles,preset):
    a,b=cage_density.node_maps(profiles['prealigned_cage'],profiles['target_cage'],
                              profiles['reference_cage'],**preset['cage'])
    return {'maps':a},b


def _save_part(out,it,stage,points):
    np.savez_compressed(out/'results'/(it['id']+'-'+stage+'.npz'),points=points)
