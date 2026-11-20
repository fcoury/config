"""Control the watcher in its dedicated tmux session."""
import fcntl
import hashlib
import os
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path


def session_name(root):
    default_root = (Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state"))
                    / "pr-review-watch").resolve()
    if root == default_root:
        return "pr-review-watch"
    return "pr-review-watch-" + hashlib.sha256(os.fsencode(root)).hexdigest()[:12]


def control(root, operation):
    session = session_name(root)
    default = session == "pr-review-watch"
    tmux = ["tmux", "-L", session]
    script = Path(__file__).resolve().parents[1] / "pr-review-watch"
    target = f"={session}:watcher.0"
    args = ["run"] if default else ["run", "--state-dir", str(root)]

    def command(*args):
        return subprocess.run([*tmux, *args], capture_output=True, text=True, timeout=8)

    def pane():
        result = command("list-panes", "-t", target, "-F", "#{pane_id}\t#{pane_dead}\t#{pane_start_command}")
        if result.returncode:
            if any(message in result.stderr for message in (
                    "no server running", "No such file or directory", "can't find session")):
                return None
            raise RuntimeError(result.stderr.strip() or "Could not inspect the watcher session")
        rows = result.stdout.splitlines()
        for row in rows:
            pane_id, dead, startup = row.split("\t", 2)
            tokens = shlex.split(startup)
            if (dead == "0" and tokens and tokens[0] in (sys.executable, "/usr/bin/python3")
                    and tokens[1:] in ([str(script), *args], [str(script), *args, "--slack-alerts"])):
                return pane_id
        raise RuntimeError("The watcher session is occupied by another command")

    def locked():
        lock = root / "watcher.lock"
        if not lock.exists():
            return False
        with lock.open("r") as file:
            try:
                fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return True
        return False

    active = pane()
    if active is None and locked():
        raise RuntimeError("A watcher is running outside the managed tmux session")
    if operation == "watcher-status":
        return {"running": active is not None}
    if operation == "watcher-start":
        if active is not None:
            return {"running": True}
        if not script.is_file():
            raise ValueError(f"Watcher script missing: {script}")
        for tool in ("codex", "gh", "git"):
            if not shutil.which(tool):
                raise RuntimeError(f"{tool} is missing from PATH on the watcher host")
        result = command("new-session", "-d", "-s", session, "-n", "watcher", "-c",
                         str(script.parent), sys.executable, str(script), *args)
        if result.returncode:
            raise RuntimeError(result.stderr.strip() or "Could not start the watcher")
        for _ in range(20):
            if pane() is None:
                raise RuntimeError("The watcher exited during startup")
            if locked():
                return {"running": True}
            time.sleep(0.15)
        raise RuntimeError("The watcher did not acquire its lock during startup")
    if active is None:
        return {"running": False}
    result = command("send-keys", "-t", active, "C-c")
    if result.returncode and pane() is not None:
        raise RuntimeError(result.stderr.strip() or "Could not stop the watcher")
    for _ in range(40):
        if not locked() and pane() is None:
            return {"running": False}
        time.sleep(0.15)
    raise RuntimeError("The watcher is still stopping. Refresh its status in a moment.")
