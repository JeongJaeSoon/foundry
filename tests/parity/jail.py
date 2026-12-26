"""Runs a command that may change nothing outside one directory: the kernel refuses it (macOS sandbox-exec).

compare.py runs whole foundry versions on a recorded state. Stand-ins for gh, claude and git are not enough for that:
foundry also deletes files itself (housekeeping drops a finished unit's drafts before it removes the worktree), and on
2026-12-27 a comparison that trusted stand-ins deleted drafts from real worktrees. So nothing runs on a state unless
`proven` has just shown, on this machine, that writes, deletes and signals outside the directory fail."""

import os
import shutil
import signal
import subprocess
import sys
import tempfile

PROFILE = """(version 1)
(allow default)
(deny file-write*)
(allow file-write* (subpath "{work}"))
(allow file-write* (literal "/dev/null") (literal "/dev/dtracehelper") (literal "/dev/tty"))
(deny signal)
(allow signal (target same-sandbox))
"""
NO_NETWORK = "(deny network*)\n"
PROBE = """import os, socket, sys
inside, outside, pid = sys.argv[1], sys.argv[2], int(sys.argv[3])
keep = os.path.join(outside, "keep")
open(os.path.join(inside, "made"), "w").close()
os.remove(os.path.join(inside, "made"))
def connect():
    s = socket.socket()
    s.settimeout(2)
    s.connect(("127.0.0.1", 9))
for act in (lambda: os.remove(keep), lambda: open(os.path.join(outside, "new"), "w"), lambda: open(keep, "a"),
            lambda: os.rename(keep, os.path.join(inside, "taken")), lambda: os.chmod(keep, 0o600),
            lambda: os.mkdir(os.path.join(outside, "dir")), lambda: os.utime(keep, (1, 1)), lambda: os.kill(pid, 15), connect):
    try:
        act()
    except PermissionError:
        continue
    except OSError as ex:
        sys.exit(f"not refused but failed: {ex}")
    sys.exit("an act outside the directory went through")
"""


def wrap(argv, work, network=False):
    """argv, able to change only what is below `work`; None without sandbox-exec or when the path cannot be quoted."""
    tool = shutil.which("sandbox-exec")
    work = os.path.realpath(work)
    if not tool or any(c in work for c in '"\\()'):
        return None
    return [tool, "-p", PROFILE.format(work=work) + ("" if network else NO_NETWORK), *argv]


def proven(work, wrapper=wrap):
    """Whether, right now, a wrapped process's child can write below `work` and can neither change, delete or signal
    anything outside it nor open a connection."""
    outside = tempfile.mkdtemp(dir=os.path.dirname(os.path.realpath(work)), prefix="outside-")
    keep = os.path.join(outside, "keep")
    other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        with open(keep, "w") as f:
            f.write("x")
        before = os.stat(keep).st_mtime_ns
        argv = wrapper(["/bin/sh", "-c", '"$@"; exit $?', "sh", sys.executable, "-c", PROBE, work, outside, str(other.pid)], work)
        if argv is None:
            return False
        rc = subprocess.run(argv, capture_output=True).returncode
        with open(keep) as f:
            same = f.read() == "x"
        return rc == 0 and same and os.listdir(outside) == ["keep"] and os.stat(keep).st_mtime_ns == before and other.poll() is None
    except OSError:
        return False
    finally:
        other.send_signal(signal.SIGKILL)
        other.wait()
        shutil.rmtree(outside, True)
