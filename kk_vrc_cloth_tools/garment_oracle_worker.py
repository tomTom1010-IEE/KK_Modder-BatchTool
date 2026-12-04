"""Run with Blender --factory-startup -b --python this-file -- config cache."""
import sys, json, types, importlib, traceback
from pathlib import Path
import numpy as np
pkg=types.ModuleType('_fitting_oracle');pkg.__path__=[str(Path(__file__).parent)];sys.modules[pkg.__name__]=pkg
api=importlib.import_module(pkg.__name__+'.garment_geometry_oracle')
args=sys.argv[sys.argv.index('--')+1:]
oracle=api.GeometryOracle(json.loads(Path(args[0]).read_text(encoding='utf-8')),args[1])
print('@@CONTACT@@'+json.dumps({'ready':True,'source_cache_hit':oracle.source_cache_hit}),flush=True)
for line in sys.stdin:
    try:
        command=json.loads(line)
        if command.get('quit'):break
        with np.load(command['path'],allow_pickle=False) as d:points=d['points']
        report,arrays=oracle.query(points,command.get('full',False))
        np.savez_compressed(command['output'],**arrays)
        api.atomic_json(str(command['output'])+'.json',report)
        print('@@CONTACT@@'+json.dumps({'output':command['output'],'totals':report['totals']}),flush=True)
    except Exception as exc:
        traceback.print_exc();print('@@CONTACT@@'+json.dumps({'error':str(exc)}),flush=True)
