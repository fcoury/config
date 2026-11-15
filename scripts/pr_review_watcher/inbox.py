"""Durable inbox and user-initiated actions on the watcher machine."""
import fcntl
import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

from . import github
from .slack import Slack


CHANNEL = "C09GDSP1J9X"  # Original #codex-pr-review requests predating the inbox.
FINISHED = ("notify", "done", "reminder_unconfirmed")


def tool_path():
    # GUI apps, SSH sessions and tmux workers can inherit different search paths.
    extra = [str(Path.home() / ".cache/codex"), "/opt/homebrew/bin", "/usr/local/bin"]
    os.environ["PATH"] = os.pathsep.join([os.environ.get("PATH", os.defpath), *extra])


def setup(db):
    db.execute("""CREATE TABLE IF NOT EXISTS review_inbox(
        job_id INTEGER PRIMARY KEY REFERENCES jobs(id), payload TEXT NOT NULL,
        reviewed INTEGER NOT NULL DEFAULT 0, checked INTEGER NOT NULL DEFAULT 0,
        deleted INTEGER NOT NULL DEFAULT 0)""")


def owned_dir(root, job_id):
    parent = root / "runs"
    path = parent / str(job_id)
    if parent.is_symlink() or path.is_symlink():
        raise ValueError("Run directory is a symbolic link")
    return path


def report(folder, filename):
    if folder:
        try:
            data = json.loads((folder / filename).read_text())
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            pass
    return {}


def post(db, root, row, channel=CHANNEL):
    if row["phase"] not in FINISHED:
        raise ValueError("This run has not finished")
    job_id = row["id"]
    if db.execute("SELECT 1 FROM review_inbox WHERE job_id=?", (job_id,)).fetchone():
        return
    folder = None
    if row["folder"] and row["head"] and row["base"]:
        expected = owned_dir(root, job_id) / row["head"] / row["base"]
        if expected == Path(row["folder"]) and expected.resolve() == expected:
            folder = expected
    meta, review, smoke = [report(folder, name) for name in ("job.json", "static.json", "smoke.json")]
    url = f"https://github.com/{row['repo']}/pull/{row['number']}"
    title = meta.get("title")
    if not title:
        try:
            title = github.run("gh", "pr", "view", url, "--json", "title", "--jq", ".title", timeout=8)
        except (OSError, RuntimeError, subprocess.TimeoutExpired):
            title = None
    note = (row["note"] or "").split("\n")[0]
    payload = dict(id=job_id, repo=row["repo"], number=row["number"], ts=row["ts"], channel=channel,
                   title=title or f"{row['repo']} #{row['number']}", note=note,
                   findings=len(review["findings"]) if isinstance(review.get("findings"), list) else None,
                   smoke=smoke.get("scenarios", []), github=url, flow=f"https://flow.apps.openai.org/prs/{row['repo']}/{row['number']}",
                   slack=f"https://openai.enterprise.slack.com/archives/{channel}/p{row['ts'].replace('.', '')}")
    with db:
        db.execute("INSERT OR IGNORE INTO review_inbox(job_id,payload) VALUES (?,?)",
                   (job_id, json.dumps(payload)))


def sync(db, root, channel=CHANNEL):
    rows = db.execute("""SELECT j.* FROM jobs j LEFT JOIN review_inbox i ON i.job_id=j.id
                         WHERE i.job_id IS NULL AND j.phase IN ('done','notify','reminder_unconfirmed')
                         ORDER BY j.ts,j.id""").fetchall()
    for row in rows:
        post(db, root, row, channel)


def listing(db):
    rows = db.execute("""SELECT i.* FROM review_inbox i JOIN jobs j ON j.id=i.job_id
                         WHERE NOT i.deleted ORDER BY j.ts,j.id""")
    return [dict(json.loads(r["payload"]), reviewed=bool(r["reviewed"]), checked=bool(r["checked"])) for r in rows]


def size(root, job_id):
    path = owned_dir(root, job_id)
    if not path.exists():
        return 0
    return int(github.run("du", "-sk", path, timeout=180).split()[0]) * 1024


def cleanup(root, job_id, repo):
    path = owned_dir(root, job_id)
    if not path.exists():
        return
    if not re.fullmatch(r"[\w-]+/[\w.-]+", repo) or repo.split("/")[1] in (".", ".."):
        raise ValueError("Invalid repository name")
    # Read registrations from the watcher's known Git stores, never from pointers
    # inside a worker's writable checkout or paths supplied by a smoke report.
    name = repo.split("/")[1]
    stores = [root / "repos" / repo, Path.home() / "code" / name,
              Path.home() / "code" / name.removesuffix("-internal")]
    for store in dict.fromkeys(stores):
        if not (store / ".git").exists() and not (store / "HEAD").is_file():
            continue
        git = ["git", "-c", "core.hooksPath=/dev/null", "-C", str(store), "worktree"]
        entries = github.run(*git, "list", "--porcelain", "-z").split("\0")
        for entry in entries:
            if not entry.startswith("worktree "):
                continue
            tree = Path(entry[9:])
            if not tree.is_relative_to(path):
                continue
            parts = tree.relative_to(path).parts
            if (len(parts) != 3 or not all(re.fullmatch("[0-9a-f]{40}", s) for s in parts[:2])
                    or parts[2] not in ("smoke-tree", "review-tree") or tree.resolve() != tree):
                raise ValueError("Unexpected registered worktree in this run")
            github.run(*git, "remove", "--force", str(tree), timeout=600)
    # Removes all attempts for this job, including smoke evidence inside them.
    # rmtree unlinks embedded symlinks without following them.
    shutil.rmtree(path)


def action(db, root, op, job_id):
    lockdir = root / "inbox-locks"
    lockdir.mkdir(mode=0o700, exist_ok=True)
    with (lockdir / str(job_id)).open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        row = db.execute("""SELECT i.*,j.phase,j.repo,j.ts FROM review_inbox i JOIN jobs j ON j.id=i.job_id
                            WHERE job_id=?""", (job_id,)).fetchone()
        if not row or row["phase"] not in FINISHED:
            raise ValueError("Unknown or unfinished review")
        if row["deleted"]:
            if op == "delete":
                return {}
            raise ValueError("This review has been deleted")
        if op == "size":
            return {"bytes": size(root, job_id)}
        if op == "delete":
            cleanup(root, job_id, row["repo"])
            with db:
                db.execute("UPDATE review_inbox SET deleted=1,payload='{}' WHERE job_id=?", (job_id,))
        elif op == "mark":
            if not row["checked"]:
                slack = Slack()
                try:
                    channel = json.loads(row["payload"])["channel"]
                    if slack.channel != channel:
                        raise ValueError("Slack channel does not match the original request")
                    slack.checkmark(row["ts"])
                finally:
                    slack.close()
            with db:
                db.execute("UPDATE review_inbox SET reviewed=1,checked=1 WHERE job_id=?", (job_id,))
        elif op in ("mark-local", "reopen"):
            with db:
                db.execute("UPDATE review_inbox SET reviewed=? WHERE job_id=?", (op == "mark-local", job_id))
        return {}
