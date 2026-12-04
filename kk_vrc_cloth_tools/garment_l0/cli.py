"""Command line for the L0 runner. Run with the managed solver Python (or any Python with the locked packages).

  python -I cli.py run JOB.json OUT_DIR --blender BLENDER_EXE [--preset L0+C|L0] [--base-state STATE.npz]
                       [--cache DIR] [--site DIR ...]
  python -I cli.py prealign JOB.json OUT_STATE.npz [--site DIR ...]            F1a state (+ -aux)
  python -I cli.py scan JOB.json OUT.json [--site DIR ...]                     lid rule revision 2 scan
  python -I cli.py foot JOB.json OUT_DIR [--site DIR ...]                      foot correction classification and A/C deltas
  python -I cli.py env [--site DIR ...]                                        dependency versions and thread settings
  python -I cli.py fit RUN_DIR --blender BLENDER_EXE [--preset L0+C|L0] [--site DIR ...]
                       G2: RUN_DIR/export (written by the add-on's exporter) -> RUN_DIR/job.json and
                       RUN_DIR/prepare.json (mesh gate) -> RUN_DIR/result (the run above). Exit code 3 = stopped by
                       the input gate; progress lines L0_STAGE / L0_BLOCKED / L0_COMPLETE on stdout.

--site prepends a site-packages directory to sys.path (given in order, each at position 0, as the research rounds
did for D:/Program/modding/cache/python/{blender-fit,garment-contact,garment-ipc,garment-visibility}).
The BLAS thread variables are set to 2 here, before numpy is imported; the frozen numerics are reproducible only so.
The package is loaded under a private name, so kk_vrc_cloth_tools/__init__.py (Blender add-on) is not executed.
"""
import os
import sys

THREAD_VARS = ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS', 'NUMEXPR_NUM_THREADS')
for _k in THREAD_VARS:
    os.environ[_k] = '2'
sys.dont_write_bytecode = True
os.environ['PYTHONDONTWRITEBYTECODE'] = '1'

import argparse  # noqa: E402
import importlib  # noqa: E402
import json  # noqa: E402
import types  # noqa: E402
from pathlib import Path  # noqa: E402

PACKAGE = 'kkvrc_garment_fit'


def load_runner():
    plugin = Path(__file__).resolve().parents[1]
    if PACKAGE not in sys.modules:
        pkg = types.ModuleType(PACKAGE); pkg.__path__ = [str(plugin)]; sys.modules[PACKAGE] = pkg
        sub = types.ModuleType(PACKAGE + '.garment_l0'); sub.__path__ = [str(plugin / 'garment_l0')]
        sys.modules[PACKAGE + '.garment_l0'] = sub; pkg.garment_l0 = sub
    return importlib.import_module(PACKAGE + '.garment_l0.runner')


def fit(runner, run_dir, blender, preset):
    """G2 end-to-end step outside Blender: job + input gate from the export, then the L0 run."""
    prepare = importlib.import_module(PACKAGE + '.garment_l0.prepare')
    print('L0_STAGE Preparing the job and checking the inputs', flush=True)
    job, gate = prepare.prepare(run_dir / 'export', run_dir / 'job.json')
    runner.write_json(run_dir / 'prepare.json', gate)
    if not gate['allowed_to_continue']:
        fraction = (gate['embedded_fraction'] or 0.0) * 100
        print(f"L0_BLOCKED the garment rig matches the Shinano reference rig only to "
              f"{gate['skeleton_similarity_residual_m'] * 1000:.2f} mm and {fraction:.1f}% of the near-body "
              f"vertices are more than 1 mm inside the body (limit 2%)", flush=True)
        sys.exit(3)
    print('L0_STAGE Prealignment, foot correction and lid scan', flush=True)
    runner.run_case(run_dir / 'job.json', run_dir / 'result', blender, preset=preset)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='command', required=True)
    r = sub.add_parser('run'); r.add_argument('job'); r.add_argument('out'); r.add_argument('--blender', required=True)
    r.add_argument('--preset', default='L0+C'); r.add_argument('--base-state'); r.add_argument('--cache')
    p = sub.add_parser('prealign'); p.add_argument('job'); p.add_argument('out')
    s = sub.add_parser('scan'); s.add_argument('job'); s.add_argument('out')
    f = sub.add_parser('foot'); f.add_argument('job'); f.add_argument('out')
    sub.add_parser('env')
    g = sub.add_parser('fit'); g.add_argument('run_dir'); g.add_argument('--blender', required=True)
    g.add_argument('--preset', default='L0+C')
    for parser in (r, p, s, f, sub.choices['env'], g):
        parser.add_argument('--site', action='append', default=[])
    a = ap.parse_args(argv)
    for site in a.site:
        sys.path.insert(0, site)
    runner = load_runner()
    if a.command == 'env':
        print(json.dumps(runner.environment(), indent=1))
        return
    if a.command == 'run':
        runner.run_case(a.job, a.out, a.blender, preset=a.preset, base_state=a.base_state, cache_dir=a.cache)
        return
    if a.command == 'fit':
        return fit(runner, Path(a.run_dir), a.blender, a.preset)
    job = runner.read_json(a.job)
    bundle = runner.store.load_bundle(job['bundle_path'])
    if a.command == 'prealign':
        points, aux = runner.prealign(job, bundle)
        print('wrote', runner.save_state(a.out, job, points, aux))
    elif a.command == 'scan':
        record, order, stop = runner.scan_lids(job, bundle)
        runner.write_json(a.out, {'case': record, 'triangle_polygon_order': order, 'stop': stop})
        print('wrote', a.out, 'items with lids:', record['items_with_lids'], 'stop:', stop)
    elif a.command == 'foot':
        out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
        points, aux = runner.prealign(job, bundle)
        corrected, summary, deltas = runner.foot_correct(job, bundle, points, 'C')
        runner.write_json(out / 'foot-correction.json', summary)
        runner.np.savez_compressed(out / 'foot-correction-deltas.npz', **deltas)
        print('reaching', summary['reaching_parts'], 'moved vertices', summary['moved_vertices'])


if __name__ == '__main__':
    main()
