"""Plain-Python tests of the G2 helpers (no bpy, no numpy): log diagnostics, process-tree cancel, job building.

    python -I tests/test_garment_fit_pure.py [RESEARCH_JOB.json]

The optional research job (for example garment-zeroshot-20261130/jobs/kk-mira-s2k.json) is rebuilt from an
equivalent export record and compared field by field, paths aside.
"""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import time
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / 'kk_vrc_cloth_tools'
PKG = 'kkvrc_g2_test'
pkg = types.ModuleType(PKG); pkg.__path__ = [str(ROOT)]; sys.modules[PKG] = pkg
sub = types.ModuleType(PKG + '.garment_l0'); sub.__path__ = [str(ROOT / 'garment_l0')]; sys.modules[PKG + '.garment_l0'] = sub


def load(name):
    spec = importlib.util.spec_from_file_location(f'{PKG}.garment_l0.{name}', ROOT / 'garment_l0' / f'{name}.py')
    module = importlib.util.module_from_spec(spec); sys.modules[spec.name] = module; spec.loader.exec_module(module)
    return module


diagnostics, process, prepare = load('diagnostics'), load('process'), load('prepare')

# -------- diagnostics
log = [
    'L0_STAGE Preparing the job and checking the inputs',
    'START c Regional Part A 100',
    'ITER c Regional Part A {"stage": "coarse", "iteration": 1, "max_step": 0.012}',
    'ITER c Regional Part A {"stage": "fine", "iteration": 20, "max_step": 0.0004}',
    'DONE c Regional Part A',
    'START c Regional B 50',
    'ITER c Regional B {"stage": "fine", "iteration": 20, "max_step": 0.0025}',
    'DONE c Regional B',
    'START c ContinueProposal Part A 100',
    'ITER c ContinueProposal Part A {"iteration": 24, "max_step_mm": 0.3}',
    'DONE c ContinueProposal Part A',
]
progress, parts, audits = diagnostics.parse(log, 2)
assert progress['regional_done'] == 2 and progress['continuation_done'] == 1, progress
assert diagnostics.progress_text(progress) == 'Continuation 1/2 parts', diagnostics.progress_text(progress)
assert parts['Part A']['regional_band'] == '0.1-1 mm' and not parts['Part A']['still_moving']
assert parts['B']['regional_band'] == '1-3 mm' and parts['B']['still_moving']
assert parts['Part A']['continuation_iterations'] == 24
done = log + ['E3_QP 1 {"status": "solved"}',
              'AUDIT Stored-precision final {"body_crossings": 3, "new_self_polygon_pairs": 1} 0.5',
              'L0_COMPLETE c L0+C F1a 12.0']
report = diagnostics.summarize(done, {'foot': {'applied': True}, 'timing_s': {'total': 12}}, 2)
assert report['progress']['complete'] and report['still_moving'] == ['B'] and report['final_audit']['body_crossings'] == 3
blocked, _, _ = diagnostics.parse(['L0_BLOCKED the rig is far off'], 2)
assert diagnostics.progress_text(blocked) == 'Stopped: the rig is far off'

# -------- process: cancel ends the whole tree (the fit and its Blender worker)
def alive(pid):
    if os.name == 'nt':
        out = subprocess.run(['tasklist', '/FI', f'PID eq {pid}', '/NH'], capture_output=True, text=True).stdout
        return str(pid) in out
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


tmp = Path(tempfile.mkdtemp(prefix='kkvrc-g2-pure-'))
child_script = tmp / 'parent.py'
child_script.write_text(
    'import subprocess, sys, time\n'
    'c = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])\n'
    'print("CHILD", c.pid, flush=True)\n'
    'time.sleep(60)\n', encoding='utf-8')
kwargs = {'creationflags': process.NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == 'nt' else {'start_new_session': True}
parent = subprocess.Popen([sys.executable, '-I', str(child_script)], stdout=subprocess.PIPE, text=True, **kwargs)
child_pid = int(parent.stdout.readline().split()[1])
assert alive(parent.pid) and alive(child_pid)
process.kill_tree(parent.pid)
parent.wait(timeout=20)
for _ in range(50):
    if not alive(child_pid):
        break
    time.sleep(0.2)
assert not alive(child_pid), 'the child survived kill_tree'

# the run folder reaches the fit in extended-length form on Windows (Blender's worker writes deep cache paths)
if os.name == 'nt':
    assert process.long_path('C:/a/b') == '\\\\?\\C:\\a\\b', process.long_path('C:/a/b')
    assert process.long_path('\\\\?\\C:\\a') == '\\\\?\\C:\\a'
    deep = Path(tempfile.mkdtemp(prefix='kkvrc-g2-deep-')) / ('d' * 120) / ('e' * 120)
    target = Path(process.long_path(deep)) / ('f' * 40 + '.json')
    target.parent.mkdir(parents=True)
    target.write_text('{}', encoding='utf-8')
    assert len(str(deep)) + 45 > 260 and target.read_text(encoding='utf-8') == '{}'
else:
    assert process.long_path('/a/b') == str(Path('/a/b').resolve())

# FitProcess.read keeps partial lines until they are complete
fp = process.FitProcess.__new__(process.FitProcess)
fp.log_path = tmp / 'fit.log'; fp._offset = 0; fp._partial = ''; fp.lines = []
fp.log_path.write_text('L0_STAGE one\nSTART c Regional A 1', encoding='utf-8')
assert fp.read() == ['L0_STAGE one'] and fp._partial == 'START c Regional A 1'
with open(fp.log_path, 'a', encoding='utf-8') as f:
    f.write('0\nDONE c Regional A\n')
assert fp.read() == ['START c Regional A 10', 'DONE c Regional A']

# -------- environment: a missing locked environment is reported with what to do
sys.modules[PKG + '.solver_environment'] = importlib.util.module_from_spec(
    importlib.util.spec_from_file_location(PKG + '.solver_environment', ROOT / 'solver_environment.py'))
sys.modules[PKG + '.solver_environment'].__spec__.loader.exec_module(sys.modules[PKG + '.solver_environment'])
environment = load('environment')
environment.runtime_root = lambda: Path(tempfile.mkdtemp(prefix='kkvrc-g2-noenv-'))
try:
    environment.detect()
    raise AssertionError('a missing environment must be reported')
except ValueError as exc:
    assert 'Install garment-fit environment' in str(exc), exc
assert environment.requirements() == ('numpy==2.5.3', 'scipy==1.18.1', 'osqp==1.1.3', 'trimesh==5.1.0', 'rtree==1.4.1')

# -------- job building (heldout28.build_tasks) against a research job
if len(sys.argv) > 1:
    research = json.loads(Path(sys.argv[1]).read_text(encoding='utf-8-sig'))
    export = tmp / 'run' / 'export'
    (export / 'parts').mkdir(parents=True)
    info = lambda it: dict(vertices=it['vertices'], polygons=it.get('polygons', 0), triangles=0,
                           attachment_semantics=it.get('attachment_semantics', {}), unknown_regions=0)
    record = dict(case_id='x', part_order=[it['id'] for it in research['items']],
                  auxiliary_order=[it['id'] for it in research['auxiliary']],
                  parts={it['id']: info(it) for it in research['items']},
                  auxiliary={it['id']: info(it) for it in research['auxiliary']},
                  similarity={'residual_m': 0.0, 'applied': False})
    (export / 'export.json').write_text(json.dumps(record), encoding='utf-8')
    job = prepare.build_job(export, tmp / 'reference' / 'shinano-kk.pair.json', case_id=research['case_id'],
                            family=research['family'], outfit=research['outfit'])
    # Item fields the frozen cleanup reads (garment_pipeline.run, garment_geometry_oracle): id, name, vertices,
    # dynamic (default True), excluded (must be falsy); older jobs carry extra label fields (object, target_path, ...).
    read = lambda items: [(it['id'], it['name'], it['vertices'], it.get('dynamic', True), bool(it.get('excluded')))
                          for it in items]
    assert read(job['items']) == read(research['items']), 'items differ'
    assert [it['id'] for it in job['auxiliary']] == [it['id'] for it in research['auxiliary']], 'auxiliary differs'
    full = lambda items: [{k: v for k, v in it.items() if k not in ('source_path', 'faces_path', 'asset_path')}
                          for it in items]
    print('item label fields equal:', full(job['items']) == full(research['items']))
    # The frozen cleanup reads schema, foot_baseline, unit_meters, bundle_path and the items; the other fields only
    # label reports (doc 26 jobs carry endpoint_parts, fitter and diagnostic_* from older rounds, doc 28 jobs do not).
    for k in ('schema', 'foot_baseline', 'unit_meters', 'case_id'):
        assert job.get(k) == research[k], (k, job.get(k), research[k])
    labels = sorted(k for k in research if k not in ('items', 'auxiliary', 'bundle_path') and job.get(k) != research[k])
    print('label-only fields that differ:', labels)
    assert all(Path(it['source_path']).name == f"{it['id']}.npz" for it in job['items'])
    print('job fields equal to', research['case_id'])
print('GARMENT_FIT_PURE_OK: diagnostics, process-tree cancel, log reading, job building')
