"""The installable zip holds every tracked file of the package (modules and data), the bone profiles and the license
files, byte for byte, and nothing else.

    python -I tests/test_build_addon.py
"""
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / 'tools'))
import build_addon  # noqa: E402

tracked = subprocess.run(['git', '-C', str(REPO), 'ls-files', '-z', 'kk_vrc_cloth_tools', 'bone_profiles'],
                         capture_output=True, check=True).stdout.decode('utf-8').split('\0')
expected = {'LICENSE': REPO / 'LICENSE', 'NOTICE.md': REPO / 'NOTICE.md'}
for name in filter(None, tracked):
    path = Path(name)
    if path.name.startswith('.'):
        continue
    inside = path.relative_to('kk_vrc_cloth_tools') if path.parts[0] == 'kk_vrc_cloth_tools' else path
    expected[inside.as_posix()] = REPO / path

with tempfile.TemporaryDirectory() as tmp:
    target = build_addon.build(Path(tmp) / 'addon.zip')
    with zipfile.ZipFile(target) as archive:
        names = {n[len('kk_vrc_cloth_tools/'):]: n for n in archive.namelist()}
        assert all(n.startswith('kk_vrc_cloth_tools/') for n in archive.namelist())
        assert set(names) == set(expected), (sorted(set(names) - set(expected)), sorted(set(expected) - set(names)))
        different = [n for n, full in names.items() if archive.read(full) != expected[n].read_bytes()]
        assert not different, different

# No Shinano data in the package (G2.1): none is tracked, and the builder refuses any shinano-* library file.
assert not build_addon.forbidden(list(expected)), build_addon.forbidden(list(expected))
assert build_addon.forbidden(['garment_l0/library/kk/shinano-body.npz', 'garment_l0/library/kk/kk-medium.json',
                              'garment_l0/shinano_reference.py']) == ['garment_l0/library/kk/shinano-body.npz']

print(f'BUILD_ADDON_OK: {len(expected)} files, package data and bone profiles included, no Shinano data')
