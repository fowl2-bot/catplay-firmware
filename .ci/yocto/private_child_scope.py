"""Linux child subreaper for bounded private build runners.

Use in a dedicated single-purpose process, before spawning any children.
Detached grandchildren remain owned by this process when their parent exits.
"""
import ctypes
import os
from pathlib import Path
import signal
import time


def become_subreaper():
    if not hasattr(os, 'pidfd_open') or not hasattr(signal, 'pidfd_send_signal'):
        raise RuntimeError('pidfd support required')
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(36, 1, 0, 0, 0) != 0:  # PR_SET_CHILD_SUBREAPER
        raise OSError(ctypes.get_errno(), 'prctl subreaper')


def children():
    result = []
    for proc in Path('/proc').iterdir():
        if not proc.name.isdigit():
            continue
        try:
            stat = (proc / 'stat').read_text().rsplit(')', 1)[1].split()
            if int(stat[1]) == os.getpid():
                result.append(int(proc.name))
        except (FileNotFoundError, ProcessLookupError, PermissionError):
            continue
    return result


def reap():
    while True:
        try:
            pid, _ = os.waitpid(-1, os.WNOHANG)
        except ChildProcessError:
            return False
        if pid == 0:
            return True


def signal_child(pid, sig):
    try:
        fd = os.pidfd_open(pid)
    except ProcessLookupError:
        return
    try:
        # Confirm it is still our direct child after acquiring stable identity.
        if pid in children():
            signal.pidfd_send_signal(fd, sig)
    except ProcessLookupError:
        pass
    finally:
        os.close(fd)


def drain_children(grace=10):
    """Call after collecting the foreground Popen result; retain lock until empty."""
    deadline = time.monotonic() + grace
    while True:
        if not reap():
            return
        current = children()
        sig = signal.SIGTERM if time.monotonic() < deadline else signal.SIGKILL
        for pid in current:
            signal_child(pid, sig)
        # Adopt any detached descendants of terminated children. Do not release
        # the caller's lock while any owned child remains (even uninterruptible).
        time.sleep(0.1)
