"""Geometry-only profile bundles and verified, content-addressed fitting caches.

No Blender or bone-rule dependency. World geometry is in metres. Body/cage
state belongs to the geometry library, independently of skeletal taxonomies.
Profile files may contain private model geometry: do not ship them by default.
"""
import hashlib
import json
import os
import tempfile
from pathlib import Path
import numpy as np
from . import cage_profiles


def digest(value):
    if isinstance(value, np.ndarray):
        return cage_profiles.array_digest(value)
    if isinstance(value, Path):
        return hashlib.sha256(value.read_bytes()).hexdigest()
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'),
                                     allow_nan=False).encode()).hexdigest()


def atomic_json(path, value):
    path = Path(path); path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent, suffix='.json.tmp')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as out:
            json.dump(value, out, indent=2, ensure_ascii=False, allow_nan=False)
        os.replace(name, path)
    finally:
        if os.path.exists(name): os.unlink(name)


def implementation_signature():
    """Invalidate all stages when a numerical dependency changes, not just main."""
    folder = Path(__file__).parent
    names = ('cage_profiles', 'cage_field', 'cage_density', 'cage_prealign',
             'garment_shape', 'garment_shape_contact', 'garment_regions',
             'garment_symmetry', 'garment_section_fit', 'garment_section_manifold', 'garment_detail_proxy',
             'garment_contact_refine', 'garment_surface_objectives',
             'garment_pipeline', 'garment_pipeline_store',
             'garment_geometry_oracle', 'cage_ablation', 'optimizer_validation')
    return {name: digest(folder / (name + '.py')) for name in names}


class ArrayCache:
    """JSON manifests + non-pickled NPZ. A corrupt hit is rebuilt, never trusted."""
    def __init__(self, root):
        self.root = Path(root); self.root.mkdir(parents=True, exist_ok=True)
        self.events = []

    def get(self, stage, manifest, calculate):
        key = digest({'stage': stage, 'inputs': manifest, 'cache_schema': 1})
        path = self.root / key[:2] / key
        path.parent.mkdir(parents=True, exist_ok=True)
        data_path = path.with_suffix('.npz'); meta_path = path.with_suffix('.json')
        status = 'MISS'
        if meta_path.exists() and data_path.exists():
            try:
                meta = json.loads(meta_path.read_text(encoding='utf-8'))
                if meta['key'] != key or meta['checksum'] != digest(data_path):
                    raise ValueError('Cache checksum mismatch')
                with np.load(data_path, allow_pickle=False) as d:
                    arrays = {k: d[k].copy() for k in d.files}
                if meta['arrays'] != {k: digest(v) for k, v in arrays.items()}:
                    raise ValueError('Array manifest mismatch')
                self.events.append({'stage': stage, 'key': key, 'status': 'HIT'})
                return arrays, meta['report']
            except (ValueError, OSError, KeyError, EOFError):
                status = 'REBUILT_CORRUPT'
        arrays, report = calculate()
        arrays = {k: np.asarray(v) for k, v in arrays.items()}
        if any(v.dtype.hasobject for v in arrays.values()):
            raise ValueError('Object arrays are not allowed in fitting caches')
        fd, temporary = tempfile.mkstemp(dir=path.parent, suffix='.npz')
        os.close(fd)
        try:
            np.savez_compressed(temporary, **arrays)
            os.replace(temporary, data_path)
        finally:
            if os.path.exists(temporary): os.unlink(temporary)
        atomic_json(meta_path, {'key': key, 'stage': stage, 'manifest': manifest,
                               'checksum': digest(data_path),
                               'arrays': {k: digest(v) for k, v in arrays.items()},
                               'report': report})
        self.events.append({'stage': stage, 'key': key, 'status': status})
        return arrays, report


def load_bundle(path):
    """Fail closed on changed body state, topology, unit, or flat-foot contract."""
    path = Path(path); descriptor = json.loads(path.read_text(encoding='utf-8'))
    if descriptor.get('schema') != 'kkvrc.garment-geometry-pair/1':
        raise ValueError('Unknown geometry-pair schema')
    if descriptor.get('foot_baseline') != 'FLAT' or descriptor.get('unit_meters') != 1:
        raise ValueError('Unified fitting requires a flat baseline in world metres')
    files = {}
    for role, spec in descriptor['files'].items():
        f = (path.parent / spec['path']).resolve()
        if digest(f) != spec['sha256']:
            raise ValueError('Geometry profile content changed: ' + role)
        files[role] = f
    profiles = {k: cage_profiles.load(files[k]) for k in
                ('source_cage', 'prealigned_cage', 'target_cage', 'reference_cage')}
    cage_profiles.pair(profiles['source_cage'], profiles['target_cage'])
    cage_profiles.pair(profiles['prealigned_cage'], profiles['target_cage'])
    for p in profiles.values():
        if p.get('unit_scale', 1) != 1 or p.get('space') != 'WORLD':
            raise ValueError('Cage units/coordinates do not match metre contract')
    arrays = {}
    for k in ('source_body', 'target_body'):
        with np.load(files[k], allow_pickle=False) as d:
            arrays[k] = {name: d[name].copy() for name in d.files}
        a = arrays[k]
        if a['points'].shape != (len(a['regions']), 3) or not np.isfinite(a['points']).all():
            raise ValueError('Invalid reference body ' + k)
    return {'descriptor': descriptor, 'profiles': profiles, **arrays,
            'prealign': json.loads(files['prealign'].read_text(encoding='utf-8')),
            'fingerprint': digest(descriptor)}


def write_bundle(path, files, *, source_id, target_id, state):
    """Register explicit reviewed geometry; never infer it from an avatar name."""
    path = Path(path)
    descriptor = {'schema': 'kkvrc.garment-geometry-pair/1', 'source_id': source_id,
                  'target_id': target_id, 'foot_baseline': 'FLAT', 'unit_meters': 1,
                  'state': state,
                  'files': {k: {'path': os.path.relpath(v, path.parent).replace('\\', '/'),
                                'sha256': digest(Path(v))} for k, v in files.items()}}
    atomic_json(path, descriptor)
    load_bundle(path)
    return descriptor
