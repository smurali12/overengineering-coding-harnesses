"""Linux command supervisor for the Harbor driver. No Docker access in container."""
import ctypes
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import time

BASE = Path("/tmp/opencode-driver-processes")


def request_dir(token):
    if not re.fullmatch(r"[a-f0-9]{32}", token):
        raise ValueError("Invalid command token")
    BASE.mkdir(mode=0o700, exist_ok=True)
    directory = BASE / token
    directory.mkdir(mode=0o700, exist_ok=True)
    return directory


def reap_tree(leader):
    # As a Linux subreaper we adopt descendants even if they call setsid().
    # Kill and reap each wave of adopted children until the kernel reports none.
    children = Path(f"/proc/self/task/{os.getpid()}/children")
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        try:
            while os.waitpid(-1, os.WNOHANG)[0]:
                pass
        except ChildProcessError:
            return
        for child in children.read_text().split():
            try:
                os.kill(int(child), signal.SIGKILL)
            except ProcessLookupError:
                pass
        time.sleep(0.01)
    raise RuntimeError(f"Could not reap command descendants for {leader}")


def run(directory, argv):
    if ctypes.CDLL(None, use_errno=True).prctl(36, 1, 0, 0, 0):
        raise OSError(ctypes.get_errno(), "PR_SET_CHILD_SUBREAPER failed")
    requested = directory / "cancel"
    if requested.exists():
        (directory / "reaped").touch()
        return 137
    try:
        # Run the supervisor from a known directory. A missing cwd or
        # executable is an ordinary task error, not a lost child.
        proc = subprocess.Popen(argv[1:], cwd=argv[0])
    except OSError as exc:
        import errno
        if exc.errno not in (errno.ENOENT, errno.ENOTDIR, errno.EACCES, errno.EPERM, errno.ENOEXEC, errno.E2BIG):
            raise
        print(f"Cannot start command: {exc.strerror}", file=sys.stderr)
        (directory / "reaped").touch()
        return 127 if exc.errno == errno.ENOENT else 126
    while True:
        if requested.exists():
            reap_tree(proc.pid)
            (directory / "reaped").touch()
            return 137
        code = proc.poll()
        if code is not None:
            reap_tree(proc.pid)
            (directory / "reaped").touch()
            return code if code >= 0 else 128 - code
        time.sleep(0.01)


def main():
    mode, token, *argv = sys.argv[1:]
    directory = request_dir(token)
    if mode == "cancel":
        (directory / "cancel").touch()
    elif mode == "verify":
        if not (directory / "reaped").is_file():
            return 125
        for entry in directory.iterdir():
            entry.unlink()
        directory.rmdir()
    elif mode == "run":
        return run(directory, argv)
    else:
        return 125
    return 0


if __name__ == "__main__":
    sys.exit(main())
