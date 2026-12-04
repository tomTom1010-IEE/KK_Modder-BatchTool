"""Job building and input gate for a G2 export (locked environment; used by `cli.py fit`).

build_job needs only the standard library; the gate imports numpy and the frozen contact module when called.

Ported from garment-zeroshot-20261130/scripts/heldout28.py (item, build_tasks):
  - job items carry the research fields (id, name, source/faces/asset paths, vertices, polygons, dynamic=True,
    attachment_semantics, pointwise_eligible=True); auxiliary parts are listed the same way;
  - mesh gate: processed vertices within 20 mm of the source body (frozen Surface.query) that are more than 1 mm
    inside it; the gate passes when at most 2% of the near-body vertices are embedded;
  - the gate only blocks when the skeleton registration was not exact enough (residual > 1 mm, doc 28 supplement 4
    rule 2); otherwise it is reported (authored inner layers can legitimately sit inside the body, doc 28 Asterielm).
"""
import json
from pathlib import Path

NEAR_M = 0.020
EMBEDDED_M = 0.001
EMBEDDED_FRACTION = 0.02
RESIDUAL_M = 0.001


def read_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def item(folder, part, info):
    path = Path(folder) / 'parts' / f'{part}.npz'
    return dict(id=part, name=part, source_path=str(path),
                faces_path=str(path.with_suffix('.faces.json')), asset_path=str(path.with_suffix('.asset.json')),
                vertices=info['vertices'], polygons=info['polygons'], dynamic=True,
                attachment_semantics=info['attachment_semantics'], pointwise_eligible=True)


def build_job(export_dir, bundle_path=None, *, case_id=None, family=None, outfit=None):
    """heldout28.build_tasks for one exported garment. The names only label logs and reports (the frozen cleanup
    reads schema, foot_baseline, unit_meters, bundle_path and the items: id, name, source/faces paths, vertices,
    dynamic, excluded); research names can be given to compare with research jobs."""
    export_dir = Path(export_dir).resolve()
    record = read_json(export_dir / 'export.json')
    # The reference library: the Shinano reference generated in the user's Blender (G2.1), named by the export.
    bundle_path = bundle_path or record.get('bundle_path')
    if not bundle_path:
        raise ValueError('The export names no reference library (bundle_path); generate the Shinano reference first')
    case = case_id or record['case_id']
    parts = [item(export_dir, p, record['parts'][p]) for p in record['part_order']]
    aux = [item(export_dir, p, record['auxiliary'][p]) for p in record['auxiliary_order']]
    return dict(schema='kkvrc.garment-fitting-job/1', case_id=case, family=family or case, outfit=outfit or case,
                assembly='main', source_avatar='shinano', target_avatar='kk',
                bundle_path=str(Path(bundle_path).resolve()), foot_baseline='FLAT', unit_meters=1,
                export_contact_identities=True, items=parts, auxiliary=aux,
                endpoint_excluded_parts=[], endpoint_parts=[], has_manual_reference=False, fitter='')


def mesh_gate(job, bundle):
    import numpy as np
    from .. import garment_shape_contact as contact
    body = bundle['source_body']
    surface = contact.Surface(body['points'], body['triangles'])
    source = np.vstack([np.load(it['source_path'], allow_pickle=False)['points'] for it in job['items']]).astype(float)
    _, _, distance, signed, _ = surface.query(source)
    near = distance <= NEAR_M
    deep = near & (signed < -EMBEDDED_M)
    near_count, deep_count = int(near.sum()), int(deep.sum())
    gate = dict(near_body_vertices=near_count, embedded_over_1mm=deep_count,
                embedded_fraction=deep_count / near_count if near_count else None,
                passed=bool(near_count and deep_count / near_count <= EMBEDDED_FRACTION), per_part={})
    offset = 0
    for it in job['items']:
        n = it['vertices']
        gate['per_part'][it['id']] = dict(vertices=n, near=int(near[offset:offset + n].sum()),
                                          deep=int(deep[offset:offset + n].sum()))
        offset += n
    return gate


def prepare(export_dir, job_path, bundle_path=None):
    """Write the job and return (job, gate report). gate['allowed_to_continue'] decides whether to run."""
    from .. import garment_pipeline_store as store
    job = build_job(export_dir, bundle_path)
    record = read_json(Path(export_dir) / 'export.json')
    bundle = store.load_bundle(job['bundle_path'])
    gate = mesh_gate(job, bundle)
    residual = record['similarity']['residual_m']
    blocking = residual > RESIDUAL_M
    gate.update(skeleton_similarity_residual_m=residual, registration_applied=record['similarity']['applied'],
                mesh_gate_required=blocking, allowed_to_continue=not blocking or gate['passed'],
                rule='doc 28 supplement 4 rule 2: the mesh gate blocks only when the skeleton residual exceeds 1 mm')
    store.atomic_json(job_path, job)
    return job, gate
