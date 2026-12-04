"""L0 runner: base state -> lid scan -> solving job -> frozen cleanup -> lid reattachment -> stage states.

Reproduces the L0 cleanup of the garment-fitting research rounds 26 (workstation), 28 and 31 (fit-1):
  base state  F1a = frozen cage_prealign.deform per part, stored as float32 (doc 26 compute.baseline).
              Preset L0+C adds foot correction C (doc 31) for the Shinano -> KK pair: parts that reach the
              forefoot get float32(float64(F1a) + delta_C) where delta_C != 0 (doc 30 prepare30); every other
              vertex, part and outfit is bitwise F1a. An explicit base state file can be given instead (the S<->C
              research cases start from the residual-field prediction R0, which is not part of this package).
  lids        lid rule revision 2 on the source parts against the bundle's source body (sc_lid_scan_v2);
              parts with lid triangles are solved on copies without them (solver_jobs26) and their lid-only
              vertices are reattached per stage (lid_faces.reattach_rings, cleanup26).
  cleanup     frozen garment_pipeline.run with the overrides of the research rounds, active only during the run:
              prealign-cage stage = base state as reference and initial (iteration_cleanup.run),
              OSQP without wall-clock limit, max_iter kept (iteration_cleanup.IterationOSQP),
              symmetric source-inner layer rows disabled (symmetric_layers.install(False): stats keys only),
              Blender geometry worker with --threads 2 and 2 BLAS threads (common.py, trace_blender.py).
Outputs (OUT/states): F1a[-aux].npz, [F1a-foot-C[-aux].npz], L0-Regional/-Continued/-E3[-aux].npz and
L0[-aux].npz (= E3), in the research state format (float32 points, offsets, part_labels, raw_regions).

The BLAS thread variables must equal THREADS before numpy is imported: use cli.py, which sets them first.
"""
import contextlib
import copy
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import time

import numpy as np

from .. import cage_prealign
from .. import garment_pipeline as pipe
from .. import garment_pipeline_store as store
from .. import garment_shape_contact as contact
from . import foot_correction, lid_faces, lid_rule2

STAGES = ('Regional', 'Continued', 'E3')
PRESETS = {'L0': None, 'L0+C': 'C'}
DEFAULT_PRESET = 'L0+C'
FOOT_PAIR = ('shinano', 'kk-cc-torso-normal-feet')   # doc 30 scope: Shinano -> KK only
THREAD_VARS = ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS', 'NUMEXPR_NUM_THREADS')
THREADS = '2'
LOCK = {'numpy': '2.5.3', 'scipy': '1.18.1', 'osqp': '1.1.3', 'trimesh': '5.1.0', 'rtree': '1.4.1'}


# ---------------------------------------------------------------- small helpers (research formats)

def read_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def write_json(path, value):
    store.atomic_json(path, value)


def arrays(path):
    with np.load(path, allow_pickle=False) as d:
        return {k: d[k].copy() for k in d.files}


def aux_path(path):
    path = Path(path)
    return path.with_name(path.stem + '-aux.npz')


def offsets_of(job):
    return np.r_[0, np.cumsum([it['vertices'] for it in job['items']])]


def state_arrays(job, points):
    """Research savestate format: float32 points, int32 offsets, part labels, raw regions of the job's parts."""
    labels = np.concatenate([np.repeat(it['id'], it['vertices']) for it in job['items']])
    regions = np.concatenate([arrays(it['source_path'])['regions'] for it in job['items']])
    return dict(points=np.asarray(points, dtype=np.float32), offsets=offsets_of(job).astype(np.int32),
                part_labels=labels, raw_regions=regions)


def save_state(path, job, points, auxiliary=None):
    path = Path(path); path.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(path, **state_arrays(job, points))
    if auxiliary is not None:
        np.savez_compressed(aux_path(path), **{k: np.asarray(v, dtype=np.float32) for k, v in auxiliary.items()})
    return path


def environment():
    versions = {}
    for name in LOCK:
        try:
            module = __import__(name)
            versions[name] = getattr(module, '__version__', 'unknown')
        except ImportError:
            versions[name] = None
    threads = {k: os.environ.get(k) for k in THREAD_VARS}
    return {'python': sys.version.split()[0], 'platform': platform.platform(), 'machine': platform.machine(),
            'processor': platform.processor(), 'versions': versions, 'lock': LOCK,
            'locked_versions': all(versions[k] == v for k, v in LOCK.items()), 'thread_environment': threads}


def check_threads():
    bad = {k: os.environ.get(k) for k in THREAD_VARS if os.environ.get(k) != THREADS}
    if bad:
        raise RuntimeError(f'BLAS thread variables must be {THREADS} before numpy is imported (use cli.py): {bad}')


# ---------------------------------------------------------------- base state

def prealign(job, bundle):
    """F1a: the frozen prealignment of every processed and auxiliary part, per part, stored as float32."""
    main, aux = [], {}
    for it in job['items'] + job.get('auxiliary', []):
        x = cage_prealign.deform(arrays(it['source_path'])['points'], bundle['prealign'])
        if it in job['items']:
            main.append(x)
        else:
            aux[it['id']] = x
    return (np.asarray(np.vstack(main), dtype=np.float32),
            {k: np.asarray(v, dtype=np.float32) for k, v in aux.items()})


def foot_applicable(bundle):
    d = bundle['descriptor']
    return (d.get('source_id'), d.get('target_id')) == FOOT_PAIR


def foot_correct(job, bundle, base, variant='C'):
    """Foot correction of doc 30/31 on the float32 base state. Returns (corrected float32, record)."""
    fc = foot_correction.FootCorrection(bundle)
    parts = {}
    for it in job['items']:
        d = pipe._read_npz(it['source_path'])
        parts[it['id']] = (d['points'], d['triangles'])
    record, deltas = foot_correction.classify_and_delta(fc, parts)
    offsets = offsets_of(job)
    delta = np.zeros(base.shape, dtype=np.float64)
    for index, it in enumerate(job['items']):
        if record[it['id']]['reaches_forefoot']:
            delta[offsets[index]:offsets[index + 1]] = deltas[f"{it['id']}::{variant}"]
    changed = np.any(delta != 0, axis=1)
    corrected = base.copy()
    corrected[changed] = base[changed].astype(float) + delta[changed]
    summary = {'variant': variant, 'reaching_parts': sorted(n for n, r in record.items() if r['reaches_forefoot']),
               'covering_parts': sorted(n for n, r in record.items() if r.get('covers_toes')),
               'moved_vertices': int(changed.sum()), 'parts': record}
    return corrected, summary, deltas


# ---------------------------------------------------------------- lids

def scan_lids(job, bundle):
    """Lid rule revision 2, as sc_lid_scan_v2.main for one job. Returns (case record, order checks, stop list)."""
    body = bundle['source_body']
    surface = contact.Surface(body['points'], body['triangles'])
    rows, order, stop = {}, {}, []
    from collections import Counter
    for kind, specs in (('item', job['items']), ('auxiliary', job.get('auxiliary', []))):
        for spec in specs:
            d = pipe._read_npz(Path(spec['source_path']))
            row = {'kind': kind, **lid_rule2.scan_part(d['points'], d['triangles'], surface)}
            faces = json.loads(Path(spec['faces_path']).read_text(encoding='utf-8'))
            try:
                lid_faces.triangle_owner(faces, d['triangles']); order[spec['id']] = 'ok'
            except ValueError as e:
                order[spec['id']] = str(e)
            if row['rev2_lid_triangles']:
                mask = np.zeros(len(d['triangles']), bool); mask[row['rev2_lid_triangle_indices']] = True
                assert np.array_equal(mask, lid_rule2.lid_mask(d['points'], d['triangles'], surface))
                if order[spec['id']] != 'ok':
                    stop.append({'part': spec['id'], 'kind': kind, 'reason': order[spec['id']]})
                else:
                    _, info = lid_faces.solver_faces(faces, d['triangles'], mask)
                    rings = lid_faces.lid_only_rings(d['triangles'], mask)
                    row.update(polygons_before=info['polygons_before'], polygons_after=info['polygons_after'],
                               removed_polygon_indices=info['removed_polygons'], split_polygons=info['split_polygons'],
                               lid_only_vertex_rings={str(k): n for k, n in sorted(Counter(rings.values()).items())})
            rows[spec['id']] = row
    computed = [r for r in rows.values() if r['computed'] and r['kind'] == 'item']
    record = {'bundle': Path(job['bundle_path']).name, 'items': len(job['items']), 'items_computed': len(computed),
              'items_with_lids': sorted(k for k, r in rows.items() if r['kind'] == 'item' and r.get('rev2_lid_triangles', 0) > 0),
              'parts': rows}
    return record, order, stop


def solver_job(job, scan, folder):
    """Solving copy of the job without the lid triangles (solver_jobs26). Returns (job, removing)."""
    lids = set(scan['items_with_lids'])
    if not lids:
        return job, False
    solved = copy.deepcopy(job)
    folder = Path(folder); folder.mkdir(parents=True, exist_ok=True)
    for part in solved['items']:
        if part['id'] not in lids:
            continue
        d = arrays(part['source_path'])
        faces = read_json(part['faces_path'])
        mask = np.zeros(len(d['triangles']), bool)
        mask[scan['parts'][part['id']]['rev2_lid_triangle_indices']] = True
        ff, counts = lid_faces.solver_faces(faces, d['triangles'], mask)
        dest = folder / Path(part['source_path']).name
        np.savez_compressed(dest, **(d | dict(triangles=d['triangles'][~mask])))
        out = dest.with_suffix('.faces.json'); write_json(out, ff)
        persisted = arrays(dest)
        lid_faces.triangle_owner(ff, persisted['triangles'])
        assert all(persisted[k].dtype == x.dtype and persisted[k].shape == x.shape and persisted[k].tobytes() == x.tobytes()
                   for k, x in d.items() if k != 'triangles')
        part.update(source_path=str(dest), faces_path=str(out), polygons=len(ff))
    return solved, True


# ---------------------------------------------------------------- cleanup with the round overrides

def _is_blender(arg, blender):
    a = str(arg)
    return Path(a).name.lower() in ('blender', 'blender.exe') or os.path.normcase(a) == os.path.normcase(str(blender))


@contextlib.contextmanager
def frozen_overrides(base, job, base_label, blender):
    """Round overrides of the research cleanup, installed for the duration of one frozen run."""
    import osqp
    offsets = offsets_of(job); ids = [it['id'] for it in job['items']]
    state = {'prealign_overrides': 0, 'osqp_setups': [], 'blender_launches': []}
    original_get = store.ArrayCache.get
    original_osqp = osqp.OSQP
    original_call = contact.ShapeContact.__call__
    original_popen = subprocess.Popen

    def field_reference(cache, stage, inputs, compute):
        if stage == 'prealign-cage':
            i = state['prealign_overrides']; state['prealign_overrides'] += 1
            p = base[offsets[i]:offsets[i + 1]].copy()
            cache.events.append({'stage': stage, 'hit': False, 'field_reference_override': base_label, 'part': ids[i]})
            return {'reference': p, 'initial': p.copy()}, {'field_reference_override': base_label, 'axial_anchor': base_label}
        return original_get(cache, stage, inputs, compute)

    class IterationOSQP(original_osqp):
        def setup(self, *args, **kwargs):
            seconds = kwargs.pop('time_limit', None)
            if 'max_iter' not in kwargs:
                raise RuntimeError('A frozen solver call has no explicit max_iter')
            state['osqp_setups'].append({'removed_time_limit_s': seconds, 'max_iter': kwargs['max_iter']})
            return super().setup(*args, **kwargs)

    def layer_call(self, x, stage, iteration, options, layers, self_contact):
        A, b, stats = original_call(self, x, stage, iteration, options, layers, self_contact)
        stats.update(layer_constraints_inner=0, layer_constraints_total=stats['layer_constraints'])
        return A, b, stats

    def popen(args, *a, **kw):
        if isinstance(args, (list, tuple)) and args and _is_blender(args[0], blender):
            args = list(args)
            if '--threads' not in args:
                args[1:1] = ['--threads', THREADS]
            if any(str(x).endswith('garment_oracle_worker.py') for x in args) and '--python' in args:
                at = args.index('--python'); args[at:at] = ['--python-expr', 'import sys; sys.dont_write_bytecode=True']
            env = dict(kw.get('env', os.environ)); env.update({k: THREADS for k in THREAD_VARS}); kw['env'] = env
            process = original_popen(args, *a, **kw)
            state['blender_launches'].append({'pid': process.pid, 'command': [str(x) for x in args]})
            return process
        return original_popen(args, *a, **kw)

    store.ArrayCache.get = field_reference
    osqp.OSQP = IterationOSQP
    contact.ShapeContact.__call__ = layer_call
    subprocess.Popen = popen
    try:
        yield state
    finally:
        store.ArrayCache.get = original_get
        osqp.OSQP = original_osqp
        contact.ShapeContact.__call__ = original_call
        subprocess.Popen = original_popen


# ---------------------------------------------------------------- one case

def run_case(job_path, out_dir, blender, *, preset=DEFAULT_PRESET, base_state=None, cache_dir=None):
    """Run L0 (or L0+C) for one job. out_dir must be new or empty. Returns the report dict."""
    check_threads()
    if preset not in PRESETS:
        raise ValueError(f'unknown preset {preset!r}; one of {sorted(PRESETS)}')
    begin = time.time()
    job_path = Path(job_path); out = Path(out_dir)
    if out.exists() and any(out.iterdir()):
        raise FileExistsError(f'output directory is not empty: {out}')
    for name in ('states', 'jobs', 'reports'):
        (out / name).mkdir(parents=True, exist_ok=True)
    job = read_json(job_path)
    bundle = store.load_bundle(job['bundle_path'])
    report = {'case': job['case_id'], 'job': str(job_path), 'preset': preset, 'blender': str(blender),
              'bundle': {'path': job['bundle_path'], 'fingerprint': bundle['fingerprint'],
                         'pair': [bundle['descriptor'].get('source_id'), bundle['descriptor'].get('target_id')]},
              'environment': environment(), 'timing_s': {}}

    tick = time.time()
    if base_state is None:
        f1a, aux = prealign(job, bundle)
        save_state(out / 'states/F1a.npz', job, f1a, aux)
        base, base_label = f1a, 'F1a'
        report['foot'] = {'applied': False, 'reason': 'preset L0' if PRESETS[preset] is None else 'pair outside doc 30 scope'}
        if PRESETS[preset] is not None and foot_applicable(bundle):
            corrected, summary, deltas = foot_correct(job, bundle, f1a, PRESETS[preset])
            report['foot'] = {'applied': True, **{k: v for k, v in summary.items() if k != 'parts'}}
            write_json(out / 'reports/foot-correction.json', summary)
            np.savez_compressed(out / 'reports/foot-correction-deltas.npz', **deltas)
            if summary['moved_vertices']:
                base_label = f"F1a-foot-{PRESETS[preset]}"
                base = corrected
                save_state(out / f'states/{base_label}.npz', job, base, aux)
    else:
        given = arrays(base_state)
        if given['offsets'].tolist() != offsets_of(job).tolist() or [str(x) for x in np.unique(given['part_labels'])] != sorted({it['id'] for it in job['items']}):
            raise ValueError('base state does not match the job parts')
        base = np.asarray(given['points'], dtype=np.float32)
        aux = arrays(aux_path(base_state)) if aux_path(base_state).exists() else {}
        base_label = 'given:' + Path(base_state).name
        report['foot'] = {'applied': False, 'reason': 'explicit base state'}
    report['base'] = base_label
    report['timing_s']['base'] = time.time() - tick

    tick = time.time()
    scan, order, stop = scan_lids(job, bundle)
    write_json(out / 'reports/lid-scan.json', {'case': scan, 'triangle_polygon_order': order, 'stop': stop})
    if stop:
        raise RuntimeError(f'lid triangles in parts that fail the triangle-polygon order check: {stop}')
    solve, removing = solver_job(job, scan, out / 'solver-inputs')
    solve_path = out / 'jobs' / ('solver-job.json' if removing else 'job.json')
    write_json(solve_path, solve)
    report['lids'] = {'items_with_lids': scan['items_with_lids'], 'solved_without_lids': removing}
    report['timing_s']['lids'] = time.time() - tick

    tick = time.time()
    points = base.astype(float)
    pipeline_out = out / 'pipeline'
    cache = Path(cache_dir) if cache_dir else out / 'cache'
    with frozen_overrides(points, solve, base_label, blender) as overrides:
        summary = pipe.run(solve_path, pipeline_out, cache, blender)
    if overrides['prealign_overrides'] != len(solve['items']):
        raise RuntimeError('prealign-cage override count differs from the number of parts')
    offsets = offsets_of(job)
    for i, it in enumerate(solve['items']):
        np.testing.assert_array_equal(arrays(pipeline_out / 'results' / (it['id'] + '-Prealign.npz'))['points'],
                                      points[offsets[i]:offsets[i + 1]])
    report['cleanup'] = {'osqp_setups': overrides['osqp_setups'], 'blender_launches': overrides['blender_launches'],
                         'summary': summary}
    report['timing_s']['cleanup'] = time.time() - tick

    for stage in STAGES:
        raw = [arrays(pipeline_out / 'results' / f"{it['id']}-{stage}.npz")['points'] for it in solve['items']]
        if removing:
            pieces = []
            for i, it in enumerate(job['items']):
                triangles = arrays(it['source_path'])['triangles']
                mask = np.zeros(len(triangles), bool)
                mask[scan['parts'][it['id']].get('rev2_lid_triangle_indices', [])] = True
                pieces.append(lid_faces.reattach_rings(raw[i], points[offsets[i]:offsets[i + 1]], triangles, mask))
            coords = np.vstack(pieces)
        else:
            coords = np.vstack(raw)
        save_state(out / f'states/L0-{stage}.npz', job, coords, aux)
        if stage == 'E3':
            save_state(out / 'states/L0.npz', job, coords, aux)
    report['timing_s']['total'] = time.time() - begin
    write_json(out / 'reports/run.json', report)
    print('L0_COMPLETE', job['case_id'], preset, base_label, round(report['timing_s']['total'], 1), flush=True)
    return report
