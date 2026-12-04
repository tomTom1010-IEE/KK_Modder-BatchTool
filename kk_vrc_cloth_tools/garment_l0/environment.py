"""Locked garment-fitting runtime (G2): a separate uv environment with the exact versions of requirements-lock.txt.

The weight solver's environment (solver_environment.py, version ranges) is not touched. This one lives next to it
(KKModderBatchTool/garment-fit) and is valid only when `cli.py env` reports locked_versions = true; the frozen
numerics are reproducible only with these versions and 2 BLAS threads (G1). No bpy imports.
"""
import json
from pathlib import Path
import subprocess
import uuid

from .. import solver_environment as base

CLI = Path(__file__).with_name('cli.py')
LOCK = Path(__file__).with_name('requirements-lock.txt')
PYTHON = '3.12'


def runtime_root():
    return base.runtime_root().parent / 'garment-fit'


def requirements():
    return tuple(line.strip() for line in LOCK.read_text(encoding='utf-8').splitlines()
                 if line.strip() and not line.lstrip().startswith('#'))


def probe(executable):
    """Run `cli.py env` with the candidate interpreter; it must report the locked versions."""
    run = subprocess.run([str(executable), '-I', str(CLI), 'env'], env=base.clean_env(), capture_output=True,
                         text=True, timeout=120, creationflags=base_flags())
    if run.returncode:
        raise ValueError((run.stderr or run.stdout)[-1000:].strip() or 'The garment-fit environment check failed')
    info = json.loads(run.stdout)
    if not info.get('locked_versions'):
        raise ValueError('The garment-fit environment does not have the locked package versions: '
                         + json.dumps(info.get('versions')))
    return info


def base_flags():
    return getattr(subprocess, 'CREATE_NO_WINDOW', 0)


def managed_python():
    return base.managed_python(runtime_root())


def detect():
    """(python, env, info) of the installed environment, or ValueError with what to do."""
    exe = managed_python()
    if not exe:
        raise ValueError('The garment-fit environment is not installed yet. Click Install garment-fit environment.')
    return exe, base.clean_env(), probe(exe)


class Installer(base.Installer):
    """The weight solver's installer (uv bootstrap, cancel, log), with the locked requirement list."""

    def __init__(self, notify=lambda message: None):
        super().__init__(runtime_root(), notify)

    def install(self):
        with base.install_lock(self.root):
            with (self.root / 'install.log').open('w', encoding='utf-8') as log:
                try:
                    uv = self.bootstrap()
                    directory = self.root / ('env-' + uuid.uuid4().hex)
                    env = base.clean_env()
                    # UV_MANAGED_PYTHON: always uv's own CPython build, never a system Python 3.12 found on PATH
                    # (G2 E1 on the workstation: a venv on an Anaconda 3.12 could not import OSQP).
                    env.update(UV_CACHE_DIR=str(self.root / 'cache'), UV_PYTHON_INSTALL_DIR=str(self.root / 'python'),
                               UV_NO_CONFIG='1', UV_NO_PROGRESS='1', UV_MANAGED_PYTHON='1')
                    self.notify(f'Creating an isolated Python {PYTHON} environment...')
                    self.run_command([uv, 'venv', '--python', PYTHON, str(directory)], env, log)
                    self.notify('Installing the locked garment-fitting packages...')
                    exe = str(base.interpreter(directory))
                    self.run_command([uv, 'pip', 'install', '--python', exe, '--only-binary', ':all:',
                                      '--index-url', 'https://pypi.org/simple', *requirements()], env, log)
                    self.notify('Checking the installed versions...')
                    info = probe(exe)
                    self.check_cancel()
                    marker = self.root / 'active.tmp'
                    marker.write_text(json.dumps({'python': exe, 'versions': info['versions']}, indent=2),
                                      encoding='utf-8')
                    marker.replace(self.root / 'active.json')
                    return exe, base.clean_env(), info
                except Exception as exc:
                    log.write('\n' + str(exc) + '\n')
                    log.flush()
                    raise
