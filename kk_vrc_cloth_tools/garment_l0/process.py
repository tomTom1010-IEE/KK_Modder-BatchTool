"""Background fit process: start `cli.py fit`, follow its log, stop the whole process tree (no bpy, no numpy).

The fit runs in the locked environment's Python; the frozen cleanup starts one Blender geometry worker
(`blender --factory-startup -b ...`) as its child. Cancelling must end both, so the process is started in its own
process group and stopped with its whole tree.
"""
import os
from pathlib import Path
import signal
import subprocess
import time

CLI = Path(__file__).with_name('cli.py')
NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
EXTENDED = '\\\\?\\'


def long_path(path):
    """The run folder as the fit process receives it: on Windows in extended-length form (\\\\?\\D:\\...).

    Every file of a fit lives below the run folder, and the frozen Blender geometry worker writes cache files with
    long names there; Blender's Python cannot open paths beyond MAX_PATH (260 characters) otherwise (G2 workstation
    check: 261 and 265 characters failed with WinError 3, the same runs with this form were bitwise identical).
    """
    text = str(Path(path).resolve())
    if os.name != 'nt' or text.startswith(EXTENDED):
        return text
    if text.startswith('\\\\'):
        return EXTENDED + 'UNC\\' + text[2:]
    return EXTENDED + text


def kill_tree(pid, timeout=10.0):
    """End a process and all of its descendants."""
    if os.name == 'nt':
        subprocess.run(['taskkill', '/PID', str(pid), '/T', '/F'], capture_output=True, creationflags=NO_WINDOW,
                       timeout=60)
        return
    try:
        group = os.getpgid(pid)
    except ProcessLookupError:
        return
    os.killpg(group, signal.SIGTERM)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            os.killpg(group, 0)
        except ProcessLookupError:
            return
        time.sleep(0.2)
    try:
        os.killpg(group, signal.SIGKILL)
    except ProcessLookupError:
        pass


class FitProcess:
    """One `cli.py fit RUN_DIR` process with its output in RUN_DIR/fit.log."""

    def __init__(self, python, env, run_dir, blender, preset):
        self.run_dir = Path(run_dir).resolve()      # the process runs with cwd = run_dir
        self.log_path = self.run_dir / 'fit.log'
        self.command = [str(python), '-I', str(CLI), 'fit', long_path(self.run_dir), '--blender', str(blender),
                        '--preset', preset]
        self._log = open(self.log_path, 'w', encoding='utf-8')
        kwargs = {}
        if os.name == 'nt':
            kwargs['creationflags'] = NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            kwargs['start_new_session'] = True
        try:
            self.process = subprocess.Popen(self.command, env=env, stdout=self._log, stderr=subprocess.STDOUT,
                                            cwd=str(self.run_dir), **kwargs)
        except Exception:
            self._log.close()
            raise
        self._offset = 0
        self._partial = ''
        self.lines = []

    def poll(self):
        return self.process.poll()

    def read(self):
        """Append the complete lines written since the last call to self.lines; return them."""
        try:
            with open(self.log_path, 'r', encoding='utf-8', errors='replace') as f:
                f.seek(self._offset)
                text = f.read()
                self._offset = f.tell()
        except OSError:
            return []
        text = self._partial + text
        pieces = text.split('\n')
        self._partial = pieces.pop()
        self.lines.extend(pieces)
        return pieces

    def stop(self):
        if self.process.poll() is None:
            kill_tree(self.process.pid)
            try:
                self.process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
        self.close()

    def close(self):
        if not self._log.closed:
            self._log.close()
