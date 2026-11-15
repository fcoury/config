"""Persistent FIFO, worker recovery, and a separately retried Slack notification outbox."""
import fcntl
import hashlib
import json
import shutil
import sqlite3
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

from . import github, inbox, workers
from .slack import Slack, SlackRejected, requests

POLL = 60
LOOKBACK = 2 * 86400


def log(message):
    print(datetime.now(timezone.utc).isoformat(timespec="seconds"), message, flush=True)


def database(root):
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    db = sqlite3.connect(root / "watcher.sqlite")
    db.row_factory = sqlite3.Row
    db.executescript("""
      CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
      CREATE TABLE IF NOT EXISTS jobs (
        id INTEGER PRIMARY KEY, ts TEXT NOT NULL, repo TEXT NOT NULL, number INTEGER NOT NULL,
        phase TEXT NOT NULL DEFAULT 'queued', note TEXT, head TEXT, base TEXT, folder TEXT,
        review_id TEXT, smoke_id TEXT, dm_since REAL, dm_attempt REAL, receipt TEXT,
        UNIQUE(ts, repo, number));
      CREATE INDEX IF NOT EXISTS fifo ON jobs(phase, ts, id);
    """)
    inbox.setup(db)
    return db


def capture(slack, start, end):
    result = []
    for ts, body in slack.messages(start, end):
        result.extend((ts, repo, number) for repo, number in requests(body, slack.user))
    return sorted(result, key=lambda r: r[0])


def poll(db, slack, now):
    cursor = db.execute("SELECT value FROM meta WHERE key='cursor'").fetchone()
    # Re-read a short overlap for search indexing lag. The unique key absorbs repeats.
    start = float(cursor[0]) - 300 if cursor else now - LOOKBACK
    end = f"{now:.6f}"
    rows = capture(slack, f"{start:.6f}", end)
    with db:
        db.executemany("INSERT OR IGNORE INTO jobs(ts,repo,number) VALUES(?,?,?)", rows)
        db.execute("INSERT OR REPLACE INTO meta VALUES('cursor',?)", (end,))


def update(db, job_id, **values):
    sql = ", ".join(key + "=?" for key in values)
    with db:
        db.execute("UPDATE jobs SET " + sql + " WHERE id=?", [*values.values(), job_id])


def gate(slack, row):
    if not slack.still_requested(row["ts"], row["repo"], row["number"]):
        return None, "request removed or edited"
    if slack.reacted(row["ts"]):
        return None, "Slack reaction"
    return github.eligibility(row["repo"], row["number"])


def prepare(db, root, row, pr):
    folder = root / "runs" / str(row["id"]) / pr["headRefOid"] / pr["baseRefOid"]
    folder.mkdir(parents=True, exist_ok=True)
    for tree in ("review-tree", "smoke-tree"):
        github.checkout(root, Path.home() / "code", row["repo"], row["number"], pr, folder / tree)
    url = f"https://github.com/{row['repo']}/pull/{row['number']}"
    (folder / "job.json").write_text(json.dumps({"url": url, "title": pr.get("title"), "head": pr["headRefOid"], "base": pr["baseRefOid"]}))
    update(db, row["id"], phase="running", folder=str(folder), head=pr["headRefOid"], base=pr["baseRefOid"])
    log(f"Started {url} at {pr['headRefOid'][:12]}")


def summary(review, smoke, drafted, unplaced, errors=()):
    parts = [f"{drafted} pending inline draft{'s' if drafted != 1 else ''}"]
    parts.extend(errors)
    incomplete = bool(unplaced or errors)
    if unplaced:
        parts.append(f"{unplaced} finding(s) kept locally without a verified inline draft")
    for role, report in (("code review", review), ("smoke", smoke)):
        if report["status"] == "blocked":
            incomplete = True
            parts.append(f"{role} blocked: " + report["detail"][:250])
    for state in ("passed", "failed", "blocked"):
        group = [s for s in smoke["scenarios"] if s["status"] == state]
        if group:
            parts.append(f"{len(group)} smoke {state}")
            if state in ("failed", "blocked"):
                incomplete |= state == "blocked"
                parts.extend(f"{s['name']}: {s['observed'][:180]}" for s in group[:5])
    return ("Review incomplete" if incomplete else "Review complete") + " · " + " · ".join(parts)


def step(db, root, slack, script, login):
    row = db.execute("""SELECT * FROM jobs WHERE phase IN ('queued','running')
                        ORDER BY (phase='running') DESC,ts,id LIMIT 1""").fetchone()
    if not row:
        return False
    job_id = row["id"]
    if row["phase"] == "queued":
        pr, reason = gate(slack, row)
        if not reason:
            done = db.execute("""SELECT id FROM jobs WHERE repo=? AND number=? AND head=?
                                 AND phase IN ('notify','reminder_unconfirmed','done') LIMIT 1""",
                              (row["repo"], row["number"], pr["headRefOid"])).fetchone()
            if done:
                reason = f"already processed as request {done[0]}"
        if reason:
            update(db, job_id, phase="skipped", note=reason)
            log(f"Skipped {row['repo']}#{row['number']}: {reason}")
            return True
        prepare(db, root, row, pr)
        row = db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
    results = [workers.result_or_start(Path(row["folder"]), role, script) for role in workers.ROLES]
    if None in results:
        return False
    pr, reason = gate(slack, row)
    if reason:
        note = f"Review stopped before draft verification · {reason}"
    elif not github.same_diff(row, pr):
        update(db, job_id, phase="queued", note="PR changed during review", head=None, base=None, review_id=None)
        return True
    else:
        review, smoke = results
        drafted, unplaced, errors = github.draft(
            row["repo"], row["number"], row["head"], review, smoke, login, row["review_id"],
            lambda key, value: update(db, job_id, **{key: value}))
        note = summary(review, smoke, drafted, unplaced, errors)
        if drafted:
            note += f"\nReview your drafts: https://github.com/{row['repo']}/pull/{row['number']}/files"
    update(db, job_id, phase="notify", note=note)
    log(f"{row['repo']}#{row['number']}: {note}")
    return True


def notification_text(row, channel, *, for_dm=False):
    repo, number = row["repo"], row["number"]
    links = [
        ("GitHub PR", f"https://github.com/{repo}/pull/{number}"),
        ("Flow", f"https://flow.apps.openai.org/prs/{repo}/{number}"),
        ("Slack request", f"https://openai.enterprise.slack.com/archives/{channel}/p{row['ts'].replace('.', '')}"),
    ]
    summary = f"{row['note']}\n{repo}#{number} at {row['head'][:12]}"
    if for_dm:
        return summary + "\n" + " · ".join(f"[{label}]({url})" for label, url in links)
    return "\n".join([summary, "Open your Slack DM with yourself for clickable links.",
                      *(f"{label}: {url}" for label, url in links)])


def deliver(db, slack, now):
    pending = db.execute("""SELECT * FROM jobs WHERE phase='notify'
                            AND (dm_attempt IS NULL OR dm_attempt < ?) ORDER BY ts,id""", (now - 120,)).fetchall()
    for row in pending:
        since = row["dm_since"] or now
        update(db, row["id"], dm_since=since, dm_attempt=now)
        url = f"https://github.com/{row['repo']}/pull/{row['number']}"
        ref = hashlib.sha256(f"{url}:{row['ts']}:{row['head']}".encode()).hexdigest()[:16]
        marker = "PR review ref " + ref
        try:
            receipt = row["receipt"]
            if not receipt and row["dm_since"] is not None:
                receipt = slack.find_dm(marker, since - 60)
            if not receipt:
                message = notification_text(row, slack.channel, for_dm=True)
                receipt = slack.notify(f"{message}\n{marker}")
        except (RuntimeError, OSError, ValueError, KeyError) as exc:
            log(f"DM pending for request {row['id']}: {exc}")
            continue

        # The connector can create personal reminders but cannot list them. Record
        # the attempt before sending so a lost response cannot schedule another alert.
        update(db, row["id"], phase="reminder_unconfirmed", receipt=receipt)
        try:
            slack.remind(notification_text(row, slack.channel))
        except SlackRejected as exc:
            update(db, row["id"], phase="notify")
            log(f"Reminder pending for request {row['id']}: {exc}")
        except (RuntimeError, OSError, ValueError, KeyError) as exc:
            log(f"Reminder unconfirmed for request {row['id']}: {exc}")
        else:
            update(db, row["id"], phase="done")
            log(f"Delivered DM and scheduled reminder for {row['repo']}#{row['number']}")


def preview(slack):
    now = time.time()
    rows = capture(slack, f"{now-LOOKBACK:.6f}", f"{now:.6f}")
    for ts, repo, number in rows:
        _, reason = gate(slack, {"ts": ts, "repo": repo, "number": number})
        print(ts, f"{repo}#{number}", reason or "eligible", flush=True)
    print(f"{len(rows)} tagged PR requests in 48 hours", flush=True)


def watch(root, script, slack_alerts=False):
    db = database(root)
    lock = (root / "watcher.lock").open("a")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        raise SystemExit("A watcher is already running for this state directory")
    for tool in ("codex", "gh", "git", "tmux"):
        if not shutil.which(tool):
            raise RuntimeError(f"{tool} is missing from PATH")
    next_poll = 0
    slack = None
    try:
        while True:
            try:
                if slack is None:
                    slack = Slack()
                    login = github.run("gh", "api", "--hostname", "github.com", "user", "--jq", ".login")
                    log("Connected to Slack and GitHub")
                now = time.time()
                if now >= next_poll:
                    poll(db, slack, now)
                    next_poll = now + POLL
                inbox.sync(db, root, slack.channel)
                if slack_alerts:
                    deliver(db, slack, now)
                else:
                    with db:
                        db.execute("""UPDATE jobs SET phase='done' WHERE phase='notify'
                                      AND id IN (SELECT job_id FROM review_inbox)""")
                progressed = step(db, root, slack, script, login)
                if not progressed:
                    time.sleep(10)
            except (RuntimeError, OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
                log(f"Retry in 60 seconds: {exc}")
                if slack is not None:
                    slack.close()
                    slack = None
                time.sleep(POLL)
    finally:
        if slack is not None:
            slack.close()
        lock.close()
        db.close()
