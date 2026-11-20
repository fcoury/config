"""Persistent FIFO, worker recovery, and a separately retried Slack notification outbox."""
import fcntl
import hashlib
import json
import shutil
import sqlite3
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

from . import github, inbox, selection, workers
from .slack import Slack, request_decision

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
        review_id TEXT, smoke_id TEXT, dm_since REAL, dm_attempt REAL, receipt TEXT, thread_ts TEXT,
        UNIQUE(ts, repo, number));
      CREATE INDEX IF NOT EXISTS fifo ON jobs(phase, ts, id);
    """)
    if not db.execute("SELECT 1 FROM pragma_table_info('jobs') WHERE name='thread_ts'").fetchone():
        with db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("SELECT 1 FROM pragma_table_info('jobs') WHERE name='thread_ts'").fetchone():
                db.execute("ALTER TABLE jobs ADD COLUMN thread_ts TEXT")
    inbox.setup(db)
    selection.setup(db)
    return db


def capture(slack, start, end, *, db=None, pending=(), budget=None):
    result, uncertain = [], []
    parents = {}
    seen = set()
    def scan(messages):
        for message in messages:
            if message.ts in seen:
                continue
            seen.add(message.ts)
            links, parent, needs_choice = request_decision(slack, message, parents, db, budget)
            result.extend((message.ts, repo, number, parent) for repo, number in links)
            uncertain.extend((message.ts, repo, number, parent) for repo, number in needs_choice)

    scan(slack.messages(start, end))
    for ts in pending:
        if ts not in seen and ts < start:
            second = int(ts.split(".")[0])
            scan(message for message in slack.messages(f"{second-1:.6f}", f"{second+2:.6f}") if message.ts == ts)
    return sorted(result, key=lambda r: r[0]), uncertain, seen


def poll(db, slack, now):
    cursor = db.execute("SELECT value FROM meta WHERE key='cursor'").fetchone()
    # Re-read the normal overlap, and revisit unresolved requests even after it expires.
    start = float(cursor[0]) - 300 if cursor else now - LOOKBACK
    end = f"{now:.6f}"
    pending = [row[0] for row in db.execute("SELECT DISTINCT ts FROM jobs WHERE phase='selection' ORDER BY ts")]
    rows, uncertain, seen = capture(slack, f"{start:.6f}", end, db=db, pending=pending, budget=[1])
    accepted = {row[:3] for row in rows}
    unresolved = {row[:3] for row in uncertain}
    with db:
        db.executemany("""INSERT INTO jobs(ts,repo,number,thread_ts) VALUES(?,?,?,?)
                          ON CONFLICT(ts,repo,number) DO UPDATE SET phase='queued',
                          thread_ts=excluded.thread_ts,note=NULL WHERE jobs.phase='selection'
                          OR (jobs.phase='skipped' AND jobs.note IN ('assignment not selected','request removed or edited')
                              AND jobs.head IS NULL AND jobs.folder IS NULL)""", rows)
        db.executemany("""INSERT INTO jobs(ts,repo,number,thread_ts,phase) VALUES(?,?,?,?,'selection')
                          ON CONFLICT(ts,repo,number) DO UPDATE SET phase='selection',note=NULL
                          WHERE (jobs.phase='queued' OR (jobs.phase='skipped' AND
                          jobs.note IN ('assignment not selected','request removed or edited')))
                          AND jobs.head IS NULL AND jobs.folder IS NULL""", uncertain)
        for job in db.execute("SELECT id,ts,repo,number FROM jobs WHERE phase='selection'").fetchall():
            key = (job["ts"], job["repo"], job["number"])
            if job["ts"] in seen and key not in accepted and key not in unresolved:
                db.execute("UPDATE jobs SET phase='skipped',note='assignment not selected' WHERE id=?", (job["id"],))
        db.execute("INSERT OR REPLACE INTO meta VALUES('cursor',?)", (end,))

def update(db, job_id, **values):
    sql = ", ".join(key + "=?" for key in values)
    with db:
        db.execute("UPDATE jobs SET " + sql + " WHERE id=?", [*values.values(), job_id])


def gate(slack, row, *, shared_request=False):
    requested = slack.still_requested(row["ts"], row["repo"], row["number"])
    if requested is None:
        return None, "assignment needs confirmation"
    if not requested:
        return None, "request removed or edited"
    if slack.has_checkmark(row["ts"]):
        return None, "Slack checkmark"
    return github.eligibility(row["repo"], row["number"], allow_mergeable=shared_request)


def manual_snapshot(row):
    try:
        return github.snapshot(row["repo"], row["number"]), None
    except github.PullRequestMissing as exc:
        return None, str(exc)


def prepare(db, root, row, pr):
    if "author" in pr:
        inbox.save_author(db, row["repo"], row["number"], pr["author"])
    retry = db.execute("SELECT attempt FROM review_retries WHERE job_id=?", (row["id"],)).fetchone()
    folder = inbox.run_folder(root, row, pr["headRefOid"], pr["baseRefOid"], retry["attempt"] if retry else 0)
    folder.mkdir(parents=True, exist_ok=True)
    for tree in ("review-tree", "smoke-tree"):
        github.checkout(root, Path.home() / "code", row["repo"], row["number"], pr, folder / tree)
    url = f"https://github.com/{row['repo']}/pull/{row['number']}"
    (folder / "job.json").write_text(json.dumps({"url": url, "title": pr.get("title"), "head": pr["headRefOid"], "base": pr["baseRefOid"]}))
    context = inbox.refresh_context(root, row["id"], retry["attempt"] if retry else 0)
    if context.is_file():
        shutil.copyfile(context, folder / "previous-findings.json")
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
    manual = db.execute("SELECT 1 FROM manual_requests WHERE job_id=?", (job_id,)).fetchone() is not None
    refresh = db.execute("""SELECT f.* FROM review_refreshes f JOIN review_retries r ON r.job_id=f.job_id
                            WHERE f.job_id=? AND f.attempt=r.attempt""", (job_id,)).fetchone()
    explicit = manual or refresh is not None
    shared_request = bool(row["thread_ts"]) or db.execute(
        "SELECT 1 FROM jobs WHERE ts=? AND id<>? AND phase NOT IN ('selection','skipped') LIMIT 1", (row["ts"], job_id)).fetchone() is not None
    if row["phase"] == "queued":
        pr, reason = manual_snapshot(row) if explicit else gate(slack, row, shared_request=shared_request)
        if not reason and explicit and pr["state"] != "OPEN":
            reason = "PR is no longer open"
        if not reason and not explicit:
            done = db.execute("""SELECT id FROM jobs WHERE repo=? AND number=? AND head=?
                                 AND phase IN ('notify','reminder_unconfirmed','done') LIMIT 1""",
                              (row["repo"], row["number"], pr["headRefOid"])).fetchone()
            if done:
                reason = f"already processed as request {done[0]}"
        if reason == "assignment needs confirmation" and not row["folder"]:
            update(db, job_id, phase="selection")
            return True
        if reason:
            if pr is not None:
                inbox.save_outcome(db, job_id, inbox.run_outcome(reason, pr))
            update(db, job_id, phase="notify" if explicit else "skipped",
                   note=f"Review incomplete · {reason}" if explicit else reason)
            log(f"Skipped {row['repo']}#{row['number']}: {reason}")
            return True
        prepare(db, root, row, pr)
        row = db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
    results = [workers.result_or_start(Path(row["folder"]), role, script) for role in workers.ROLES]
    if None in results:
        return False
    pr, reason = manual_snapshot(row) if explicit else gate(slack, row, shared_request=shared_request)
    outcome = None
    if explicit and (reason or pr["state"] != "OPEN"):
        outcome = inbox.run_outcome(reason or pr["state"].lower(), pr)
        review, smoke = results
        note = summary(review, smoke, 0, 0) + " · GitHub PR is closed or unavailable"
    elif reason:
        outcome = inbox.run_outcome(reason, pr)
        note = f"Review stopped before draft verification · {reason}"
    elif not github.same_diff(row, pr):
        inbox.save_outcome(db, job_id, None)
        update(db, job_id, phase="queued", note="PR changed during review", head=None, base=None, review_id=None)
        return True
    else:
        review, smoke = results
        refresh = db.execute("SELECT * FROM review_refreshes WHERE job_id=?", (job_id,)).fetchone()
        old_pending = False
        if refresh and refresh["previous_review_id"]:
            old = next((r for r in github.api(f"repos/{row['repo']}/pulls/{row['number']}/reviews", pages=True)
                        if str(r["id"]) == refresh["previous_review_id"]), None)
            old_pending = bool(old and github.pending(old, refresh["previous_head"], login))
        if old_pending:
            drafted, unplaced, errors = 0, len(github.report_findings(review, smoke)), [
                "Previous pending GitHub draft preserved. Resolve it on GitHub before adding the updated findings."]
        else:
            drafted, unplaced, errors = github.draft(
                row["repo"], row["number"], row["head"], review, smoke, login, row["review_id"],
                lambda key, value: update(db, job_id, **{key: value}))
        note = summary(review, smoke, drafted, unplaced, errors)
        if drafted:
            note += f"\nReview your drafts: https://github.com/{row['repo']}/pull/{row['number']}/files"
    inbox.save_outcome(db, job_id, outcome or inbox.run_outcome(note))
    update(db, job_id, phase="notify", note=note)
    log(f"{row['repo']}#{row['number']}: {note}")
    return True


def notification_text(row, channel):
    repo, number = row["repo"], row["number"]
    links = [
        ("GitHub PR", f"https://github.com/{repo}/pull/{number}"),
        ("Flow", f"https://flow.apps.openai.org/prs/{repo}/{number}"),
        ("Slack request", f"https://openai.enterprise.slack.com/archives/{channel}/p{row['ts'].replace('.', '')}"),
    ]
    summary = f"{row['note']}\n{repo}#{number} at {row['head'][:12]}"
    return summary + "\n" + " · ".join(f"[{label}]({url})" for label, url in links)


def deliver(db, slack, now):
    pending = db.execute("""SELECT * FROM jobs WHERE phase='notify'
                            AND id NOT IN (SELECT job_id FROM manual_requests)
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
                message = notification_text(row, slack.channel)
                receipt = slack.notify(f"{message}\n{marker}")
        except (RuntimeError, OSError, ValueError, KeyError) as exc:
            log(f"DM pending for request {row['id']}: {exc}")
            continue

        update(db, row["id"], phase="done", receipt=receipt)
        log(f"Delivered DM for {row['repo']}#{row['number']}")


def preview(slack):
    now = time.time()
    with sqlite3.connect(":memory:") as db:
        db.row_factory = sqlite3.Row
        selection.setup(db)
        rows, uncertain, _ = capture(slack, f"{now-LOOKBACK:.6f}", f"{now:.6f}", db=db, budget=[3])
    for ts, repo, number, _ in rows:
        print(ts, f"{repo}#{number}", "selected", flush=True)
    for ts, repo, number, _ in uncertain:
        print(ts, f"{repo}#{number}", "needs reviewer selection", flush=True)
    print(f"{len(rows)} selected PR requests in 48 hours", flush=True)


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
    approval_worker = ThreadPoolExecutor(max_workers=1)
    approval = None
    try:
        while True:
            try:
                if slack is None:
                    slack = Slack()
                    slack.selection_db = db
                    login = github.run("gh", "api", "--hostname", "github.com", "user", "--jq", ".login")
                    log("Connected to Slack and GitHub")
                now = time.time()
                if now >= next_poll:
                    poll(db, slack, now)
                    next_poll = now + POLL
                inbox.sync(db, root, slack.channel)
                if approval is None or approval.done():
                    if approval is not None and approval.exception() is not None:
                        log("Could not update the approval suggestion cache")
                    approval = approval_worker.submit(inbox.precompute_approval, root)
                if slack_alerts:
                    deliver(db, slack, now)
                with db:
                    db.execute("""UPDATE jobs SET phase='done' WHERE phase='notify'
                                  AND id IN (SELECT job_id FROM review_inbox)
                                  AND (NOT ? OR id IN (SELECT job_id FROM manual_requests))""",
                               (slack_alerts,))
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
        approval_worker.shutdown(wait=False, cancel_futures=True)
        if slack is not None:
            slack.close()
        lock.close()
        db.close()
