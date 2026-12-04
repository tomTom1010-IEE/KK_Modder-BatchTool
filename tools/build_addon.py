"""Build the installable add-on zip (Edit > Preferences > Add-ons > Install from Disk).

    python tools/build_addon.py /path/to/kk_vrc_cloth_tools-<version>.zip

Contents, all under kk_vrc_cloth_tools/: LICENSE and NOTICE.md; every module of the package; the package's data files
(garment_l0/library reference data, requirements-lock.txt and MANIFEST.json, needed by Garment Fit); and the
authoritative bone-profile JSON files from bone_profiles/. Caches and dotfiles are left out. Library files are
hash-checked when loaded, so every file is copied byte for byte.

No Shinano data may be packaged (G2.1, user decision 03-04/12/2026): the Shinano side of the reference library is
generated in the user's Blender (garment_l0/shinano_reference.py). A build that would contain a shinano-* library
file is refused.
"""
import argparse
import zipfile
from pathlib import Path

DATA_SUFFIXES = {'.py', '.json', '.npz', '.txt'}
REQUIRED = ('__init__.py', 'garment_l0/requirements-lock.txt', 'garment_l0/MANIFEST.json',
            'garment_l0/shinano_reference.py', 'garment_l0/library/kk/kk-body-reference.npz',
            'garment_l0/library/kk/target-body.npz', 'garment_l0/library/kk/kk-medium.json',
            'garment_l0/library/kk/kk-flat-baseline.json', 'bone_profiles/mmd_conventions_v1.json')


def forbidden(names):
    """Package entries that would distribute Shinano data (any shinano-* file in a library folder)."""
    return [n for n in names if '/library/' in '/' + n and Path(n).name.lower().startswith('shinano-')]


def package_files(package):
    for path in sorted(package.rglob('*')):
        relative = path.relative_to(package)
        if (path.is_file() and path.suffix in DATA_SUFFIXES and '__pycache__' not in relative.parts
                and not any(part.startswith('.') for part in relative.parts)):
            yield path, relative.as_posix()


def build(destination):
    repo = Path(__file__).resolve().parents[1]
    package = repo / 'kk_vrc_cloth_tools'
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    names = []
    with zipfile.ZipFile(destination, 'w', zipfile.ZIP_DEFLATED) as archive:
        def add(path, name):
            archive.write(path, 'kk_vrc_cloth_tools/' + name)
            names.append(name)
        for name in ('LICENSE', 'NOTICE.md'):
            add(repo / name, name)
        for path, name in package_files(package):
            add(path, name)
        for path in sorted((repo / 'bone_profiles').glob('*.json')):
            add(path, 'bone_profiles/' + path.name)
    missing = [name for name in REQUIRED if name not in names]
    if missing:
        destination.unlink()
        raise SystemExit(f'build incomplete, missing: {missing}')
    refused = forbidden(names)
    if refused:
        destination.unlink()
        raise SystemExit(f'build refused, Shinano data must not be packaged: {refused}')
    return destination


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('destination')
    args = parser.parse_args()
    print(build(args.destination))
