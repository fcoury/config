import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from pr_review_watcher import controller as c, github, slack, workers

USER = "U123456"
TS = "1700000000.000001"
HEAD = "a" * 40
BASE = "b" * 40
PR = {"state": "OPEN", "headRefOid": HEAD, "baseRefOid": BASE, "baseRefName": "main",
      "isInMergeQueue": False, "mergeStateStatus": "BLOCKED", "reviewDecision": "REVIEW_REQUIRED"}
URL = "https://github.com/acme/app/pull/42"
FINDING = {"path": "a.py", "side": "RIGHT", "line": 4, "body": "Handle an empty input here."}
SMOKE = {"head": HEAD, "status": "complete", "evidence": "evidence", "detail": "",
         "scenarios": [{"name": "empty input", "status": "failed", "expected": "empty list", "observed": "crash"}]}


class WatcherTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.db = c.database(self.root)
        self.addCleanup(self.db.close)
        self.slack = Mock(user=USER, channel="C123")
        self.slack.reacted.return_value = False
        self.slack.still_requested.return_value = True

    def test_mentions_and_search_wire_format(self):
        text = f"### Result 1 of 1\nChannel: #codex-pr-review (ID: C123)\nMessage_ts: {TS}\nText: \n<@{USER}|Felipe> {URL}"
        self.assertEqual(list(slack.messages(text)), [("C123", TS, f" \n<@{USER}|Felipe> {URL}")])
        self.assertEqual(slack.requests(text, USER), [("acme/app", 42)])
        for token in ("@felipe.coury", "<@U1234567>", "@channel"):
            self.assertEqual(slack.requests(f"{token} {URL}", USER), [])
        self.assertEqual(slack.requests(f"<@{USER}> https://github.com.example/acme/app/pull/42", USER), [])
        self.assertEqual(list(slack.messages("# Search Results\nNo results found.")), [])
        with self.assertRaises(RuntimeError):
            list(slack.messages("search failed"))
        seen = set()
        self.assertEqual(slack.next_cursor({"pagination_info": "use cursor: `abc`"}, seen), "abc")
        with self.assertRaises(RuntimeError):
            slack.next_cursor({"pagination_info": "use cursor: `abc`"}, seen)

    def test_atomic_discovery_restart_and_fifo(self):
        tagged = f"<@{USER}> {URL}"
        def broken(*args):
            yield TS, tagged
            raise RuntimeError("page two unavailable")
        self.slack.messages.side_effect = broken
        with self.assertRaises(RuntimeError):
            c.poll(self.db, self.slack, 1700000001)
        self.assertEqual(self.db.execute("SELECT count(*) FROM jobs").fetchone()[0], 0)
        self.assertIsNone(self.db.execute("SELECT * FROM meta").fetchone())
        self.slack.messages.side_effect = None
        self.slack.messages.return_value = [(TS, tagged), ("1699999999.123456", tagged), (TS, tagged)]
        c.poll(self.db, self.slack, 1700000001)
        self.slack.messages.assert_called_with("1699827201.000000", "1700000001.000000")
        # Restart using a fresh database connection; replay the overlap and add a reaction.
        with c.database(self.root) as restarted:
            c.poll(restarted, self.slack, 1700000005)
            self.slack.reacted.return_value = True
            c.step(restarted, self.root, self.slack, "script", "viewer")
        rows = self.db.execute("SELECT ts,phase FROM jobs ORDER BY ts").fetchall()
        self.assertEqual([tuple(r) for r in rows], [("1699999999.123456", "skipped"), (TS, "queued")])

    def test_edited_request_drops_tag(self):
        self.slack.still_requested.return_value = False
        with patch.object(github, "eligibility") as github_check:
            _, reason = c.gate(self.slack, {"ts": TS, "repo": "acme/app", "number": 42})
        self.assertEqual(reason, "request removed or edited")
        github_check.assert_not_called()

    def test_github_gate(self):
        with patch.object(github, "snapshot", side_effect=github.PullRequestMissing("PR missing")):
            self.assertEqual(github.eligibility("acme/app", 42), (None, "PR missing"))
        cases = [({"state": "MERGED"}, [], "merged"), ({"state": "CLOSED"}, [], "closed"),
                 ({"mergeStateStatus": "CLEAN", "reviewDecision": None}, [], "ready to merge"),
                 ({"mergeStateStatus": "UNSTABLE", "reviewDecision": None}, [], "ready to merge"),
                 ({"isInMergeQueue": True}, [], "ready to merge"),
                 ({}, ["CHANGES_REQUESTED"], "already reviewed"), ({}, ["APPROVED"], "already reviewed"),
                 ({}, ["COMMENTED", "DISMISSED"], None)]
        for change, reviews, reason in cases:
            with self.subTest(change=change, reviews=reviews), patch.object(github, "snapshot", return_value={**PR, **change}), \
                    patch.object(github, "api", return_value=[{"state": v} for v in reviews]):
                self.assertEqual(github.eligibility("acme/app", 42)[1], reason)
        with patch.object(github, "snapshot", return_value={**PR, "mergeStateStatus": "UNKNOWN"}), \
                patch.object(github, "api", return_value=[]), self.assertRaises(RuntimeError):
            github.eligibility("acme/app", 42)

    def test_draft_writes_only_pending_reviews_and_threads(self):
        writes = []
        def run(*args, data):
            writes.append((args, json.loads(data)))
            return '{"id":22}'
        comment = {**FINDING, "body": "Review me"}
        with patch.object(github, "run", side_effect=run):
            github.create_pending("repos/acme/app/pulls/42", HEAD, "tag", {"key": comment})
            github.append_pending("viewer-pending-review", comment)
        args, payload = writes[0]
        self.assertIn("repos/acme/app/pulls/42/reviews", args)
        self.assertEqual(payload, {"commit_id": HEAD, "body": "tag", "comments": [comment]})
        args, payload = writes[1]
        self.assertIn("graphql", args)
        self.assertIn("addPullRequestReviewThread(input:{pullRequestReviewId:$review", payload["query"])
        self.assertEqual(payload["variables"], {"review": "viewer-pending-review", **comment})

    def test_pending_review_preserved_and_retry_reconciles_comments(self):
        review = {"findings": [FINDING]}
        smoke = {**SMOKE, "scenarios": [{**SMOKE["scenarios"][0], "anchor": FINDING}]}
        target = {"id": 42, "node_id": "R42", "state": "PENDING", "user": {"login": "viewer"},
                  "submitted_at": None, "commit_id": HEAD, "body": "My own draft"}
        saved = {("other.py", 2, "My manual comment")}
        failed = [False]
        def append(node, c):
            self.assertEqual(node, "R42")
            saved.add((c["path"], c["line"], c["body"].splitlines()[-1]))
            if not failed[0]:
                failed[0] = True
                raise RuntimeError("lost response after adding thread")
        def api(path, pages=False):
            if path.endswith("/files"):
                return [{"filename": "a.py", "patch": "@@ -3 +4 @@\n-old\n+new"}]
            self.assertTrue(path.endswith("/reviews"))
            return [target]
        with patch.object(github, "api", side_effect=api), patch.object(github, "create_pending") as create, \
                patch.object(github, "read_pending_comments", side_effect=lambda *a: set(saved)), \
                patch.object(github, "append_pending", side_effect=append) as add:
            args = ("acme/app", 42, HEAD, review, smoke, "viewer", "42", Mock())
            with self.assertRaisesRegex(RuntimeError, "lost response"):
                github.draft(*args)
            self.assertEqual(github.draft(*args), (2, 0, []))
            self.assertEqual(github.draft(*args), (2, 0, []))
            self.assertEqual(add.call_count, 2)
            create.assert_not_called()
            self.assertIn(("other.py", 2, "My manual comment"), saved)

    def test_new_review_confirmed_pending_and_unanchored_smoke_stays_private(self):
        r = {"id": 99, "node_id": "R99", "state": "PENDING", "submitted_at": None,
             "commit_id": HEAD, "user": {"login": "viewer"}, "body": ""}
        confirmed = set()
        def create(pull, sha, tag, comments):
            self.assertEqual(len(comments), 1)
            marker, item = next(iter(comments.items()))
            confirmed.add((item["path"], item["line"], marker))
            return r
        args = ("acme/app", 42, HEAD, {"findings": [FINDING]}, SMOKE, "viewer", None, Mock())
        with patch.object(github, "api", side_effect=[
                [{"filename": "a.py", "patch": "@@ -1 +4 @@\n-a\n+b"}], []]), \
                patch.object(github, "create_pending", side_effect=create), \
                patch.object(github, "read_pending_comments", return_value=confirmed) as verify, \
                patch.object(github, "append_pending") as add:
            self.assertEqual(github.draft(*args), (1, 1, []))
            verify.assert_called_once_with("R99", HEAD, "viewer")
            add.assert_not_called()
        note = c.summary({"status": "complete"}, SMOKE, 1, 1)
        self.assertIn("1 pending inline draft", note)
        self.assertIn("empty input: crash", note)

    def test_do_not_recreate_or_append_to_submitted_or_stale_review(self):
        target = {"id": 22, "node_id": "R22", "state": "PENDING", "submitted_at": None,
                  "user": {"login": "viewer"}, "commit_id": HEAD, "body": ""}
        for reviews in ([{**target, "state": "COMMENTED"}], [{**target, "commit_id": BASE}], []):
            with patch.object(github, "api", side_effect=[
                    [{"filename": "a.py", "patch": "@@ -1 +4 @@\n-a\n+b"}], reviews]), \
                    patch.object(github, "create_pending") as create, patch.object(github, "append_pending") as add:
                count, missing, warnings = github.draft("acme/app", 42, HEAD, {"findings": [FINDING]},
                                                        {"scenarios": []}, "viewer", "22", Mock())
                self.assertEqual((count, missing), (0, 1))
                self.assertTrue(warnings)
                create.assert_not_called()
                add.assert_not_called()

    def test_verify_pending_state_fails_closed(self):
        node = {"state": "COMMENTED", "submittedAt": "now", "commit": {"oid": HEAD},
                "author": {"login": "viewer"}, "comments": {"nodes": []}}
        with patch.object(github, "run", return_value=json.dumps([{"data": {"node": node}}])), \
                self.assertRaises(github.FeedbackRejected):
            github.read_pending_comments("R1", HEAD, "viewer")

    def test_changed_head_and_reaction_before_drafting(self):
        self.db.execute("INSERT INTO jobs(ts,repo,number,phase,head,base,folder) VALUES(?,?,42,'running',?,?,?)",
                        (TS, "acme/app", HEAD, BASE, str(self.root)))
        self.db.commit()
        with patch.object(workers, "result_or_start", return_value={}), \
                patch.object(github, "eligibility", return_value=({**PR, "headRefOid": "c" * 40}, None)), \
                patch.object(github, "draft") as draft:
            self.assertTrue(c.step(self.db, self.root, self.slack, "script", "viewer"))
            self.assertEqual(self.db.execute("SELECT phase FROM jobs").fetchone()[0], "queued")
            self.slack.reacted.return_value = True
            c.step(self.db, self.root, self.slack, "script", "viewer")
            draft.assert_not_called()

    def test_main_advancing_does_not_invalidate_unchanged_diff(self):
        row = dict(repo="acme/app", head=HEAD, base=BASE, folder=str(self.root))
        with patch.object(github, "run", side_effect=[BASE, BASE, BASE, "d" * 40]):
            self.assertTrue(github.same_diff(row, {**PR, "baseRefOid": "c" * 40}))
            self.assertFalse(github.same_diff(row, {**PR, "baseRefOid": "e" * 40}))

    def test_uncertain_dm_is_found_even_on_second_history_page(self):
        client = object.__new__(slack.Slack)
        client.user = USER
        history = "Channel: #DM (D123)\n\n=== Message from Felipe at now === \nMessage TS: " + TS + "\n"
        client.call = Mock(side_effect=[
            {"messages": history + "unrelated", "pagination_info": "use cursor: `next`"},
            {"messages": history + "PR review ref abc\n", "pagination_info": "no more pages"}])
        self.assertEqual(client.find_dm("PR review ref abc", 1), "message_ts:" + TS)
        self.assertEqual(client.call.call_args.args[1]["cursor"], "next")

    def test_dm_recovers_lost_response(self):
        self.db.execute("INSERT INTO jobs(ts,repo,number,phase,head,note) VALUES(?,?,42,'notify',?,?)",
                        (TS, "acme/app", HEAD, "Review complete"))
        self.db.commit()
        self.slack.notify.side_effect = RuntimeError("response lost after send")
        c.deliver(self.db, self.slack, 300)
        self.slack.find_dm.return_value = "message_ts:" + TS
        c.deliver(self.db, self.slack, 421)
        self.assertEqual(self.slack.notify.call_count, 1)
        self.slack.remind.assert_called_once()
        reminder = self.slack.remind.call_args.args[0]
        self.assertEqual(reminder.splitlines()[-3:], [
            "GitHub PR: https://github.com/acme/app/pull/42",
            "Flow: https://flow.apps.openai.org/prs/acme/app/42",
            "Slack request: https://openai.enterprise.slack.com/archives/C123/p1700000000000001"])
        self.assertIn("DM with yourself", reminder)
        dm = self.slack.notify.call_args.args[0]
        links = " · ".join(f"[{label}]({url})" for label, url in
                           (line.split(": ", 1) for line in reminder.splitlines()[-3:]))
        self.assertEqual(dm.splitlines()[-2], links)
        self.assertTrue(dm.splitlines()[-1].startswith("PR review ref "))
        self.assertEqual(self.db.execute("SELECT phase FROM jobs").fetchone()[0], "done")

    def test_reminder_retry_keeps_dm_receipt_and_ambiguous_send_is_not_duplicated(self):
        self.db.execute("INSERT INTO jobs(ts,repo,number,phase,head,note) VALUES(?,?,42,'notify',?,?)",
                        (TS, "acme/app", HEAD, "Review complete"))
        self.db.commit()
        self.slack.notify.return_value = "dm-receipt"
        self.slack.remind.side_effect = [slack.SlackRejected("ratelimited"), RuntimeError("response lost")]
        for now in [300, 421, 542]:
            c.deliver(self.db, self.slack, now)
        self.slack.notify.assert_called_once()
        self.slack.find_dm.assert_not_called()
        self.assertEqual(self.slack.remind.call_count, 2)
        self.assertEqual(tuple(self.db.execute("SELECT phase,receipt FROM jobs").fetchone()),
                         ("reminder_unconfirmed", "dm-receipt"))

    def test_reminder_uses_technical_and_checks_slack_confirmation(self):
        client = object.__new__(slack.Slack)
        client.user = USER
        client.names = {"slack_create_reminder": "slack.slack_create_reminder"}
        client.thread = "test-thread"
        client.rpc = Mock(side_effect=[
            {"content": [{"text": "Action completed."}],
             "structuredContent": {"ok": True, "reminder": {"user": USER, "id": "Rm123"}}},
            {"isError": True, "structuredContent": {"ok": False, "error": "ratelimited"}},
            {"content": [{"text": "{}"}]}])
        client.remind("review and links")
        params = client.rpc.call_args.args[1]
        self.assertEqual(params["tool"], "slack.slack_create_reminder")
        self.assertEqual(params["arguments"], {
            "team_id": "T0BQTNSUF", "time": "in 1 minute", "text": "review and links"})
        with self.assertRaises(slack.SlackRejected):
            client.remind("retry later")
        with self.assertRaisesRegex(RuntimeError, "did not confirm"):
            client.remind("unknown outcome")

    def test_workers_invoke_distinct_skills_and_surface_failure(self):
        (self.root / "job.json").write_text(json.dumps({"url": URL, "head": HEAD, "base": BASE}))
        for tree in ("review-tree", "smoke-tree"):
            (self.root / tree).mkdir()
        fake = self.root / "codex"
        fake.write_text("""#!/usr/bin/env python3
import json, pathlib, sys
assert sys.argv[1] == 'exec' and '--output-schema' in sys.argv
if '$branch-smoke-test' in sys.argv[-1]:
    sys.exit(1)
assert '$pr-reviewer code only, dont run tests' in sys.argv[-1]
assert sys.argv[sys.argv.index('--sandbox')+1] == 'read-only'
pathlib.Path(sys.argv[sys.argv.index('--output-last-message')+1]).write_text(json.dumps(
    dict(head='a'*40, status='complete', detail='', findings=[])))
""")
        fake.chmod(0o700)
        with patch.dict(os.environ, PATH=str(self.root) + os.pathsep + os.environ["PATH"]):
            for role in workers.ROLES:
                workers.execute(self.root, role)
        review = json.loads((self.root / "static.json").read_text())
        smoke = json.loads((self.root / "smoke.json").read_text())
        self.assertEqual(review["status"], "complete")
        self.assertIn("smoke blocked", c.summary(review, smoke, 0, 0))
        self.assertIn("Review incomplete", c.summary(review, smoke, 0, 0))


if __name__ == "__main__":
    unittest.main()
