import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pr_review_watcher import controller, github, inbox
from pr_review_watcher.slack import Slack, SlackRejected


class InboxTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.db = controller.database(self.root)
        self.addCleanup(self.db.close)
        self.head, self.base = "f" * 40, "e" * 40
        for i, phase in [(2, "done"), (1, "notify"), (3, "running")]:
            folder = self.root / "runs" / str(i) / self.head / self.base
            folder.mkdir(parents=True)
            (folder / "job.json").write_text(json.dumps({"title": f"Review {i}"}))
            (folder / "static.json").write_text('{"findings":[{}]}')
            (folder / "smoke.json").write_text('{"scenarios":[]}')
            self.db.execute("INSERT INTO jobs(id,ts,repo,number,phase,folder,head,base,note) VALUES(?,?,?,?,?,?,?,?,?)",
                            (i, f"1700000000.{i:06d}", "org/test-inbox", 100+i, phase, str(folder),
                             self.head, self.base, "Review complete"))
        self.db.commit()
        inbox.sync(self.db, self.root, "C123")

    def test_post_mark_and_reopen(self):
        items = inbox.listing(self.db)
        self.assertEqual([r["id"] for r in items], [1,2])
        self.assertEqual(items[0]["slack"], "https://openai.enterprise.slack.com/archives/C123/p1700000000000001")
        self.assertEqual(items[0]["findings"], 1)
        with patch.object(inbox, "Slack") as client:
            slack = client.return_value
            slack.channel = "C123"
            slack.checkmark.side_effect = RuntimeError("lost response")
            with self.assertRaises(RuntimeError):
                inbox.action(self.db, self.root, "mark", 1)
            self.assertFalse(inbox.listing(self.db)[0]["reviewed"])
            slack.checkmark.side_effect = None
            inbox.action(self.db, self.root, "mark", 1)
            inbox.action(self.db, self.root, "reopen", 1)
            self.assertTrue(inbox.listing(self.db)[0]["checked"])
            inbox.action(self.db, self.root, "mark", 1)
            self.assertTrue(inbox.listing(self.db)[0]["reviewed"])
            self.assertEqual(slack.checkmark.call_count, 2)
            slack.checkmark.assert_called_with("1700000000.000001")

    def test_live_item_keeps_its_identity_until_results_are_saved(self):
        with self.db:
            self.db.execute("UPDATE jobs SET phase='queued' WHERE id=3")
        self.assertEqual([r["id"] for r in inbox.listing(self.db)], [1, 2])
        queued = inbox.listing(self.db, live_root=self.root)[2]
        self.assertEqual((queued["id"], queued["processingState"]), (3, "queued"))
        self.assertFalse(queued["reviewed"])
        with self.db:
            self.db.execute("UPDATE jobs SET phase='running' WHERE id=3")
        folder = self.root / "runs/3" / self.head / self.base
        (folder / "smoke.json").unlink()
        running = inbox.listing(self.db, live_root=self.root)[2]
        self.assertEqual(running["title"], "Review 3")
        self.assertTrue(running["codeFinished"])
        self.assertFalse(running["smokeFinished"])
        self.assertNotIn("canSubmit", running)
        with self.db:
            self.db.execute("UPDATE jobs SET phase='notify' WHERE id=3")
        self.assertEqual(inbox.listing(self.db, live_root=self.root)[2]["processingState"], "notify")
        inbox.sync(self.db, self.root)
        ready = inbox.listing(self.db, live_root=self.root)[2]
        self.assertEqual(ready["id"], queued["id"])
        self.assertNotIn("processingState", ready)
        self.assertTrue(ready["canSubmit"])

    def test_shared_slack_checkmark_waits_for_both_reviews(self):
        with self.db:
            self.db.execute("UPDATE jobs SET ts='1700000000.000001' WHERE id=2")
        with patch.object(inbox, "Slack") as client:
            client.return_value.channel = "C123"
            self.assertEqual(inbox.action(self.db, self.root, "mark", 1), {"slackDeferred": True})
            client.assert_not_called()
            first, second = inbox.listing(self.db)
            self.assertTrue(first["reviewed"])
            self.assertFalse(first["checked"])
            self.assertFalse(second["reviewed"])
            self.assertEqual(inbox.action(self.db, self.root, "mark", 2), {"slackDeferred": False})
            client.return_value.checkmark.assert_called_once_with("1700000000.000001")
        self.assertTrue(all(item["reviewed"] and item["checked"] for item in inbox.listing(self.db)))

    def test_skipped_request_leaves_live_inbox(self):
        with self.db:
            self.db.execute("UPDATE jobs SET phase='skipped' WHERE id=3")
        self.assertEqual([r["id"] for r in inbox.listing(self.db, live_root=self.root)], [1, 2])

    def test_pasted_pr_reuses_inbox_item_or_queues_without_slack(self):
        self.assertEqual(inbox.find_pr(self.db, "https://github.com/Org/Test-Inbox/pull/102/files#diff"),
                         {"id": 2})
        url = "https://github.com/Org/Test-Inbox/pull/124"
        self.assertEqual(inbox.find_pr(self.db, url), {"id": None})
        pr = {"title": "On-demand review", "author": {"login": "author"}, "state": "OPEN",
              "headRefOid": self.head, "baseRefOid": self.base}
        with patch.object(github, "snapshot", return_value=pr) as snapshot:
            job_id = inbox.find_pr(self.db, url, queue=True)["id"]
            self.assertEqual(inbox.find_pr(self.db, url, queue=True), {"id": job_id})
            snapshot.assert_called_once()
        manual = next(item for item in inbox.listing(self.db, live_root=self.root) if item["id"] == job_id)
        self.assertEqual((manual["title"], manual["author"], manual["processingState"]),
                         ("On-demand review", "author", "queued"))
        self.assertNotIn("slack", manual)
        with self.assertRaisesRegex(ValueError, "GitHub pull request URL"):
            inbox.find_pr(self.db, "https://github.com.example/Org/Test-Inbox/pull/124")
        with self.db:
            self.db.execute("UPDATE jobs SET phase='skipped' WHERE id=3")
        code = {"status": "complete", "findings": []}
        smoke = {"status": "complete", "scenarios": []}
        with patch.object(github, "snapshot", return_value=pr), patch.object(github, "checkout"), \
                patch.object(github, "draft", return_value=(0, 0, [])) as draft, \
                patch.object(controller, "gate") as slack_gate, \
                patch.object(controller.workers, "result_or_start", side_effect=[code, smoke]):
            self.assertTrue(controller.step(self.db, self.root, None, "watcher", "viewer"))
            slack_gate.assert_not_called()
            draft.assert_called_once()
        inbox.sync(self.db, self.root)
        ready = next(item for item in inbox.listing(self.db) if item["id"] == job_id)
        self.assertTrue(ready["canSubmit"])
        self.assertNotIn("slack", ready)
        with patch.object(inbox, "Slack") as slack:
            inbox.action(self.db, self.root, "mark", job_id)
            slack.assert_not_called()

    def test_codex_context_is_scoped_to_review_attempt(self):
        folder = self.root / "runs/1" / self.head / self.base
        tree = folder / "review-tree"
        tree.mkdir()
        (tree / ".git").touch()
        evidence = folder / "smoke-tree" / "evidence.txt"
        evidence.parent.mkdir()
        evidence.write_text("Sanitized smoke evidence")
        (folder / "smoke.json").write_text(json.dumps({"scenarios": [], "evidence": str(evidence)}))
        original_home = self.root / "existing-codex-home"
        original_home.mkdir()
        (original_home / "auth.json").touch()
        with patch.dict(os.environ, CODEX_HOME=str(original_home)), \
                patch.object(github, "snapshot", return_value={"headRefOid": self.base}), \
                patch.object(github, "run", side_effect=[self.head, "", self.head]) as run, \
                patch.object(inbox.subprocess, "run", side_effect=[
                    subprocess.CompletedProcess([], 1), subprocess.CompletedProcess([], 0)]), \
                patch.object(inbox.shutil, "which", return_value="/path/to/codex"):
            with self.assertRaisesRegex(ValueError, "attempt changed"):
                inbox.action(self.db, self.root, "open-codex", 1, {"attempt": 1})
            first = inbox.action(self.db, self.root, "open-codex", 1, {"attempt": 0})
            second = inbox.action(self.db, self.root, "open-codex", 1, {"attempt": 0})
            self.assertEqual(first, second)
            self.assertEqual((first["head"], first["currentHead"]), (self.head, self.base))
            launch = run.call_args_list[1].args
            self.assertIn("read-only", launch)
            for path in (folder / "static.json", folder / "smoke.json", evidence):
                self.assertIn(str(path), launch[-1])
        self.assertTrue((folder / "codex-home" / "review-context.json").is_file())
        self.assertTrue((folder / "codex-home" / "auth.json").is_symlink())
        self.assertTrue(inbox.listing(self.db, live_root=self.root)[0]["canOpenCodex"])
        with patch.object(inbox, "close_run_sessions"):
            inbox.action(self.db, self.root, "clean", 1)
        self.assertFalse(folder.exists())
        self.assertTrue((original_home / "auth.json").exists())
        self.assertFalse(inbox.listing(self.db, live_root=self.root)[0].get("canOpenCodex", False))
        with self.assertRaisesRegex(ValueError, "checkout is unavailable"):
            inbox.action(self.db, self.root, "open-codex", 1, {"attempt": 0})

    def test_author_backfill_includes_ready_and_running_reviews(self):
        with patch.object(github, "snapshot", side_effect=[
            {"author": {"login": "first"}}, {"author": None}, {"author": {"login": "third"}}
        ]) as snapshot:
            self.assertEqual(inbox.backfill_authors(self.db), {"updated": 3, "remaining": 0})
            self.assertEqual(inbox.backfill_authors(self.db), {"updated": 0, "remaining": 0})
            self.assertEqual(snapshot.call_count, 3)
        items = inbox.listing(self.db, live_root=self.root)
        self.assertEqual([item["author"] for item in items], ["first", None, "third"])

    def test_shared_request_shows_skipped_sibling_without_adding_inbox_item(self):
        row = self.db.execute("SELECT ts FROM jobs WHERE id=2").fetchone()
        with self.db:
            self.db.execute("UPDATE jobs SET ts=?, phase='skipped', note='ready to merge' WHERE id=3", (row["ts"],))
        first, second = inbox.listing(self.db, live_root=self.root)
        self.assertNotIn("relatedRequests", first)
        self.assertEqual(second["id"], 2)
        self.assertEqual(second["relatedRequests"], [
            {"id": 3, "repo": "org/test-inbox", "number": 103, "phase": "skipped", "reason": "ready to merge",
             "reviewed": False, "ignored": False, "github": "https://github.com/org/test-inbox/pull/103"}])

    def test_mark_local_preserves_checkmark_and_never_contacts_slack(self):
        with patch.object(inbox, "Slack") as client:
            for _ in range(2):
                inbox.action(self.db, self.root, "mark-local", 1)
            item = inbox.listing(self.db)[0]
            self.assertTrue(item["reviewed"])
            self.assertFalse(item["checked"])
            client.assert_not_called()

            client.return_value.channel = "C123"
            inbox.action(self.db, self.root, "mark", 1)
            client.return_value.checkmark.assert_called_once_with("1700000000.000001")
            client.reset_mock()
            inbox.action(self.db, self.root, "reopen", 1)
            inbox.action(self.db, self.root, "mark-local", 1)
            item = inbox.listing(self.db)[0]
            self.assertTrue(item["reviewed"])
            self.assertTrue(item["checked"])
            client.assert_not_called()

    def test_ignore_removes_only_this_run_and_archives_without_reviewing(self):
        with self.db:
            self.db.execute("UPDATE jobs SET ts=(SELECT ts FROM jobs WHERE id=1) WHERE id=2")
            self.db.execute("INSERT INTO approval_suggestions VALUES (1,0,0,'An approval')")
        run = self.root / "runs/1"
        with patch.object(inbox, "Slack") as slack, patch.object(github, "submit_review") as submit:
            for _ in range(2):
                inbox.action(self.db, self.root, "ignore", 1, {"attempt": 0})
            self.assertFalse(run.exists())
            self.assertTrue((self.root / "runs/2").is_dir())
            self.assertFalse(self.db.execute("SELECT * FROM approval_suggestions").fetchall())
            inbox.sync(self.db, self.root)
            ignored, sibling, _ = inbox.listing(self.db, live_root=self.root)
            self.assertTrue(ignored["ignored"] and ignored["dataRemoved"])
            self.assertFalse(ignored["reviewed"] or ignored["checked"] or ignored["canSubmit"])
            self.assertTrue(sibling["relatedRequests"][0]["ignored"])
            self.assertFalse(sibling["ignored"])
            self.assertEqual(inbox.action(self.db, self.root, "mark", 2), {"slackDeferred": True})
            for op in ("mark", "mark-local", "submit", "retry"):
                with self.assertRaisesRegex(ValueError, "Move this ignored review"):
                    inbox.action(self.db, self.root, op, 1)
            slack.assert_not_called()
            submit.assert_not_called()
        inbox.action(self.db, self.root, "reopen", 1)
        reopened = inbox.listing(self.db)[0]
        self.assertFalse(reopened["ignored"] or reopened["reviewed"])
        self.assertTrue(reopened["dataRemoved"])

    def test_ignore_stale_request_and_cleanup_failure_keep_review_in_inbox(self):
        with patch.object(inbox, "cleanup", side_effect=OSError("disk busy")) as cleanup:
            with self.assertRaisesRegex(ValueError, "review changed"):
                inbox.action(self.db, self.root, "ignore", 1, {"attempt": 3})
            cleanup.assert_not_called()
            with self.assertRaisesRegex(OSError, "disk busy"):
                inbox.action(self.db, self.root, "ignore", 1, {"attempt": 0})
        item = inbox.listing(self.db)[0]
        self.assertFalse(item["ignored"] or item["reviewed"] or item.get("dataRemoved"))
        self.assertTrue((self.root / "runs/1").is_dir())
        inbox.action(self.db, self.root, "ignore", 1, {"attempt": 0})
        self.assertTrue(inbox.listing(self.db)[0]["ignored"])

    def test_ignored_migration_preserves_existing_reviewed_rows(self):
        with self.db:
            self.db.execute("UPDATE review_inbox SET reviewed=1 WHERE job_id=1")
            # Recreate the table with the schema used by previous watcher versions.
            self.db.execute("ALTER TABLE review_inbox RENAME TO before_migration")
            self.db.execute("""CREATE TABLE review_inbox(job_id INTEGER PRIMARY KEY, payload TEXT NOT NULL,
                reviewed INTEGER NOT NULL DEFAULT 0, checked INTEGER NOT NULL DEFAULT 0, deleted INTEGER NOT NULL DEFAULT 0)""")
            self.db.execute("INSERT INTO review_inbox SELECT job_id,payload,reviewed,checked,deleted FROM before_migration")
            self.db.execute("DROP TABLE before_migration")
        inbox.setup(self.db)
        inbox.setup(self.db)
        self.assertEqual([(r["reviewed"], r["ignored"]) for r in inbox.listing(self.db)],
                         [(True, False), (False, False)])

    def test_cleanup_removes_registered_trees_only_for_finished_job(self):
        store = self.root / "repos/org/test-inbox"
        store.mkdir(parents=True)
        github.run("git", "init", store)
        github.run("git", "-C", store, "-c", "user.email=test@example.org", "-c", "user.name=test",
                   "-c", "commit.gpgsign=false", "commit", "--allow-empty", "-m", "fixture")
        run = self.root / "runs/1" / self.head / self.base
        for name in ("smoke-tree", "review-tree", "retry-1/smoke-tree"):
            github.run("git", "-C", store, "worktree", "add", "--detach", run / name, "HEAD")
        (run / "smoke-tree/untracked-log").write_text("scratch")
        external = self.root / "keep"
        external.mkdir()
        (run / "external-evidence").symlink_to(external)
        self.assertGreater(inbox.action(self.db, self.root, "size", 1)["bytes"], 0)
        with self.assertRaises(ValueError):
            inbox.action(self.db, self.root, "delete", 3)
        inbox.action(self.db, self.root, "delete", 1)
        inbox.action(self.db, self.root, "delete", 1)
        inbox.sync(self.db, self.root)
        self.assertEqual([r["id"] for r in inbox.listing(self.db)], [2])
        self.assertTrue(external.exists())
        self.assertTrue((self.root / "runs/2").exists())
        self.assertFalse(run.parents[1].exists())
        self.assertNotIn("smoke-tree", github.run("git", "-C", store, "worktree", "list"))

    def test_reject_symlinked_job_root(self):
        path = self.root / "runs/1"
        path.rename(self.root / "keep")
        path.symlink_to(self.root / "keep")
        with self.assertRaises(ValueError):
            inbox.action(self.db, self.root, "delete", 1)
        self.assertTrue((self.root / "keep").exists())

    @unittest.skipUnless(shutil.which("tmux"), "requires tmux")
    def test_remove_data_keeps_review_and_closes_only_its_sessions(self):
        run = self.root / "runs/1"
        (run / "evidence.txt").write_text("fixture evidence")
        socket = "prw-test-" + self.root.name
        tmux = ["tmux", "-L", socket]
        github.run(*tmux, "new-session", "-d", "-s", "this-review", "-c", run, "sleep", "60")
        self.addCleanup(lambda: github.run(*tmux, "kill-server"))
        github.run(*tmux, "new-session", "-d", "-s", "another-review", "-c", self.root, "sleep", "60")
        github.run(*tmux, "split-window", "-d", "-t", "=another-review:", "-c", run, "sleep", "60")
        inbox.action(self.db, self.root, "mark-local", 1)
        for _ in range(2):
            inbox.action(self.db, self.root, "clean", 1)
        first, second = inbox.listing(self.db)
        self.assertEqual((first["id"], first["findings"], first["reviewed"], first["dataRemoved"]), (1, 1, True, True))
        self.assertEqual(second["id"], 2)
        self.assertFalse(run.exists())
        self.assertEqual(github.run(*tmux, "list-sessions", "-F", "#{session_name}"), "another-review")

    @unittest.skipUnless(shutil.which("tmux"), "requires tmux")
    def test_cleanup_after_files_are_gone_closes_session_on_custom_socket(self):
        run = self.root / "runs/1"
        tmux = ["tmux", "-L", "prw-test-" + self.root.name]
        github.run(*tmux, "new-session", "-d", "-s", "smoke", "-c", run, "sleep", "60")
        self.addCleanup(subprocess.run, [*tmux, "kill-server"], capture_output=True)
        shutil.rmtree(run)
        inbox.action(self.db, self.root, "clean", 1)
        sessions = subprocess.run([*tmux, "list-sessions"], capture_output=True, text=True)
        self.assertNotIn("smoke", sessions.stdout)
        self.assertNotEqual(sessions.returncode, 0)

    def test_slack_wire_contract(self):
        slack = object.__new__(Slack)
        slack.names = {"slack_add_reaction": "connector.slack_add_reaction"}
        slack.thread, slack.channel = "thread", "C123"
        with patch.object(slack, "rpc", return_value={"structuredContent":{"result":None}, "content":[]}) as rpc:
            slack.checkmark("1700000000.000001")
            self.assertEqual(rpc.call_args.args[1]["arguments"],
                             {"channel_id":"C123","message_ts":"1700000000.000001","emoji":"white_check_mark"})
            rpc.return_value = {"isError":True,"content":[]}
            with self.assertRaises(SlackRejected): slack.checkmark("1700000000.000001")

    def test_default_cleanup_keeps_summary_with_open_evidence(self):
        run = self.root / "runs/1"
        evidence = run / "evidence.txt"
        evidence.write_text("fixture evidence")
        with evidence.open() as reader:
            inbox.action(self.db, self.root, "clean", 1)
            self.assertEqual(reader.read(), "fixture evidence")
        self.assertFalse(run.exists())
        first, second = inbox.listing(self.db)
        self.assertTrue(first["dataRemoved"])
        self.assertEqual(first["findings"], 1)
        self.assertEqual(second["id"], 2)

    def test_force_remove_still_rejects_symlinked_job_root(self):
        run = self.root / "runs/1"
        outside = self.root / "outside"
        run.rename(outside)
        run.symlink_to(outside)
        with self.assertRaisesRegex(ValueError, "symbolic link"):
            inbox.action(self.db, self.root, "force-delete", 1)
        self.assertTrue(outside.exists())

    def test_submit_records_receipt_before_optional_followup(self):
        review_url = "https://github.com/org/test-inbox/pull/101#pullrequestreview-4"
        request = {"event": "APPROVE", "body": "  Looks good!  ", "attempt": 0}
        with patch.object(github, "submit_review", return_value=review_url) as submit:
            self.assertEqual(inbox.action(self.db, self.root, "submit", 1, request), {"url": review_url})
            inbox.action(self.db, self.root, "submit", 1, request)
            submit.assert_called_once_with("org/test-inbox", 101, self.head, None, "1700000000.000001:0",
                                           "APPROVE", "Looks good!")
            with self.assertRaisesRegex(ValueError, "different"):
                inbox.action(self.db, self.root, "submit", 1, dict(request, event="COMMENT"))
            with self.assertRaisesRegex(ValueError, "run changed"):
                inbox.action(self.db, self.root, "submit", 2, dict(request, attempt=1))
        item = inbox.listing(self.db)[0]
        self.assertTrue(item["reviewed"])
        self.assertFalse(item["checked"])
        self.assertFalse(item["canSubmit"])
        self.assertEqual(item["githubReview"], review_url)
        self.assertTrue((self.root / "runs/1").exists())

    def test_submit_uses_saved_draft_and_recovers_lost_response(self):
        user = {"login": "reviewer"}
        receipt = {"state": "CHANGES_REQUESTED", "body": "Fix this\n\n<!-- review-inbox:key -->",
                   "html_url": "https://github.com/org/test-inbox/pull/101#pullrequestreview-7",
                   "submitted_at": "now", "user": user}
        pending = dict(receipt, id=7, state="PENDING", submitted_at=None, commit_id=self.head)
        with patch.object(github, "api", side_effect=[user, [pending], user, [receipt]]), \
                patch.object(github, "snapshot", return_value={"state": "OPEN", "headRefOid": self.head}) as snapshot, \
                patch.object(github, "run", return_value=json.dumps(receipt)) as run:
            for _ in range(2):
                self.assertEqual(github.submit_review("org/test-inbox", 101, self.head, "7", "key",
                                                       "REQUEST_CHANGES", "Fix this"), receipt["html_url"])
            snapshot.assert_called_once()
            run.assert_called_once()
            self.assertIn("repos/org/test-inbox/pulls/101/reviews/7/events", run.call_args.args)
            self.assertEqual(json.loads(run.call_args.kwargs["data"])["event"], "REQUEST_CHANGES")

    def test_submit_refuses_changed_head_and_unrelated_pending_review(self):
        user = {"login": "reviewer"}
        with patch.object(github, "api", side_effect=[user, [], user, [{"user": user, "id": 7, "state": "PENDING"}]]), \
                patch.object(github, "snapshot", side_effect=[{"state": "OPEN", "headRefOid": self.base},
                                                             {"state": "OPEN", "headRefOid": self.head}]), \
                patch.object(github, "run") as run:
            with self.assertRaisesRegex(ValueError, "head differs"):
                github.submit_review("org/test-inbox", 101, self.head, None, "key", "APPROVE", "")
            with self.assertRaisesRegex(ValueError, "did not save"):
                github.submit_review("org/test-inbox", 101, self.head, None, "key", "APPROVE", "")
            run.assert_not_called()

    def test_submit_can_create_approval_or_comment_without_drafts(self):
        user = {"login": "reviewer"}
        for event, state, body in [("APPROVE", "APPROVED", ""), ("COMMENT", "COMMENTED", "Feedback")]:
            receipt = {"state": state, "html_url": "review-url", "submitted_at": "now"}
            with self.subTest(event=event), patch.object(github, "api", side_effect=[user, []]), \
                    patch.object(github, "snapshot", return_value={"state": "OPEN", "headRefOid": self.head}), \
                    patch.object(github, "run", return_value=json.dumps(receipt)) as run:
                self.assertEqual(github.submit_review("org/test-inbox", 101, self.head, None, "key", event, body),
                                 "review-url")
                self.assertIn("repos/org/test-inbox/pulls/101/reviews", run.call_args.args)
                payload = json.loads(run.call_args.kwargs["data"])
                self.assertEqual((payload["event"], payload["commit_id"]), (event, self.head))

    def test_suggestion_uses_luna_and_previous_review_messages(self):
        with self.db:
            self.db.execute("UPDATE review_inbox SET reviewed=1 WHERE job_id=1")
        with patch.object(github, "recent_review_examples", return_value=["LGTM"]) as history, \
                patch.object(github, "run", return_value="Looks good!") as run:
            self.assertEqual(inbox.action(self.db, self.root, "suggest", 2), {"text": None})
            inbox.precompute_approval(self.root)
            inbox.precompute_approval(self.root)
            self.assertEqual(inbox.action(self.db, self.root, "suggest", 2), {"text": "Looks good!"})
            self.assertEqual(inbox.listing(self.db)[1]["approvalText"], "Looks good!")
            self.assertEqual(inbox.approval_examples(self.db, "org/test-inbox"), ["LGTM"])
            history.assert_called_once_with("org/test-inbox", 5)
            run.assert_called_once()
            self.assertIn("gpt-6-luna", run.call_args.args)
            self.assertIn('"previous_messages": ["LGTM"]', run.call_args.kwargs["data"])

    def test_approval_includes_verified_codex_findings_and_rejects_abbreviated_reply(self):
        with self.db:
            self.db.execute("UPDATE jobs SET review_id='7' WHERE id=1")
        comments = [{"body": f"First\n\n<!-- pr-review-watch:{self.head}:123abc -->"},
                    {"body": f"Second\n\n<!-- pr-review-watch:{self.head}:abc123 -->"},
                    {"body": "Manually drafted comment"}]
        with patch.object(github, "saved_draft_comments", return_value=comments), \
                patch.object(github, "recent_review_examples", return_value=[]), \
                patch.object(github, "run", return_value="Approved otherwise.") as run:
            inbox.precompute_approval(self.root)
            self.assertIn('"inline_codex_findings": 2', run.call_args.kwargs["data"])
        self.assertEqual(inbox.listing(self.db)[0]["approvalText"],
                         "Left two findings from Codex inline, otherwise approved.")

    def test_approval_without_findings_rejects_invented_caveat(self):
        with patch.object(github, "recent_review_examples", return_value=[]), \
                patch.object(github, "run", return_value="Approved otherwise."):
            self.assertEqual(inbox.generate_approval(self.db, "org/test-inbox", 0), "LGTM, thanks!")

    def test_findings_distinguish_pending_and_local_comments(self):
        folder = self.root / "runs/1" / self.head / self.base
        local = [{"path": "src/a.rs", "line": 3, "body": "Draft feedback"},
                 {"path": "src/b.rs", "line": 9, "body": "Draft feedback"}]
        (folder / "static.json").write_text(json.dumps({"findings": local}))
        with self.db:
            self.db.execute("UPDATE jobs SET review_id='7' WHERE id=1")
        draft = dict(local[0], body=f"Draft feedback\n\n<!-- pr-review-watch:{self.head}:123abc -->")
        with patch.object(github, "saved_draft_comments", return_value=[draft]) as github_draft:
            findings = inbox.action(self.db, self.root, "findings", 1)
            github_draft.assert_called_once_with("org/test-inbox", 101, self.head, "7")
        self.assertEqual(findings["pending"], local[:1])
        self.assertEqual(findings["local"], local[1:])
        with patch.object(github, "saved_draft_comments", side_effect=RuntimeError("offline")):
            findings = inbox.action(self.db, self.root, "findings", 1)
        self.assertTrue(findings["draftUnavailable"])
        self.assertEqual(findings["local"], local)

    def test_draft_findings_keeps_review_open_and_reuses_pending_comments(self):
        folder = self.root / "runs/1" / self.head / self.base
        anchor = {"path": "app.py", "line": 4, "side": "RIGHT"}
        (folder / "static.json").write_text(json.dumps({"head": self.head, "findings": [
            {**anchor, "body": "Handle empty input."}, {**anchor, "line": 90, "body": "Outside the diff."}]}))
        (folder / "smoke.json").write_text(json.dumps({"head": self.head, "scenarios": [
            {"status": "failed", "name": "Empty input", "expected": "No rows", "observed": "Crash",
             "anchor": anchor}]}))
        pending = {"id": 42, "node_id": "R42", "user": {"login": "me"}, "state": "PENDING",
                   "commit_id": self.head, "submitted_at": None, "body": "My draft"}
        saved = set()

        def api(path, pages=False):
            if path == "user":
                return {"login": "me"}
            if path.endswith("/files"):
                return [{"filename": "app.py", "patch": "@@ -4 +4 @@\n-old\n+new"}]
            self.assertTrue(path.endswith("/reviews"))
            return [pending]

        def append(node, comment):
            self.assertEqual(node, "R42")
            saved.add((comment["path"], comment["line"], comment["body"].splitlines()[-1]))

        before = self.db.execute("SELECT * FROM review_inbox WHERE job_id=1").fetchone()
        pr = {"state": "OPEN", "headRefOid": self.head, "baseRefOid": self.base}
        with patch.object(github, "snapshot", return_value=pr), patch.object(github, "api", side_effect=api), \
                patch.object(github, "read_pending_comments", side_effect=lambda *args: saved.copy()), \
                patch.object(github, "append_pending", side_effect=append) as add, \
                patch.object(github, "submit_review") as submit, patch.object(inbox, "Slack") as slack, \
                patch.object(inbox, "cleanup") as clean:
            for _ in range(2):
                self.assertEqual(inbox.action(self.db, self.root, "draft-findings", 1, {"attempt": 0}),
                                 {"pending": 2, "unplaced": 1, "errors": []})
            self.assertEqual(add.call_count, 2)
            submit.assert_not_called()
            slack.assert_not_called()
            clean.assert_not_called()
        self.assertEqual(self.db.execute("SELECT review_id FROM jobs WHERE id=1").fetchone()[0], "42")
        self.assertEqual(self.db.execute("SELECT * FROM review_inbox WHERE job_id=1").fetchone(), before)

    def test_draft_findings_refuses_stale_runs_and_removed_data(self):
        def draft(attempt=0):
            return inbox.action(self.db, self.root, "draft-findings", 1, {"attempt": attempt})

        with patch.object(github, "draft") as writer:
            with self.assertRaisesRegex(ValueError, "attempt changed"):
                draft(1)
            for state, head in [("OPEN", "c" * 40), ("MERGED", self.head)]:
                with patch.object(github, "snapshot", return_value={"state": state, "headRefOid": head}), \
                        self.assertRaisesRegex(ValueError, "closed or its diff changed"):
                    draft()
            inbox.action(self.db, self.root, "clean", 1)
            with self.assertRaisesRegex(ValueError, "data is unavailable"):
                draft()
            writer.assert_not_called()

    def test_retry_reuses_inbox_item_but_not_failed_results(self):
        with self.db:
            self.db.execute("UPDATE jobs SET phase='done' WHERE id=1")
            self.db.execute("UPDATE jobs SET phase='skipped' WHERE id=3")
            self.db.execute("""UPDATE review_inbox SET payload=json_set(payload,'$.note','Review incomplete')
                               WHERE job_id=1""")
        old_folder = self.root / "runs/1" / self.head / self.base
        for _ in range(2):
            inbox.action(self.db, self.root, "retry", 1)
        self.assertEqual(inbox.listing(self.db)[0]["retryState"], "queued")
        self.assertEqual(self.db.execute("SELECT attempt FROM review_retries").fetchone()[0], 1)
        with self.assertRaisesRegex(ValueError, "Wait"):
            inbox.action(self.db, self.root, "force-clean", 1)
        with self.assertRaisesRegex(ValueError, "successfully"):
            inbox.action(self.db, self.root, "retry", 2)

        pr = dict(headRefOid=self.head, baseRefOid=self.base, title="Review 1")
        connection = object.__new__(Slack)
        with patch.object(controller, "gate", return_value=(None, "Slack reaction")):
            controller.step(self.db, self.root, connection, "script", "viewer")
        self.assertEqual(inbox.listing(self.db)[0]["retryReason"], "Slack reaction")
        inbox.action(self.db, self.root, "retry", 1)
        row = self.db.execute("SELECT * FROM jobs WHERE id=1").fetchone()
        with patch.object(github, "checkout"):
            controller.prepare(self.db, self.root, row, pr)
        new = old_folder / "retry-2"
        self.assertTrue((old_folder / "static.json").exists())
        self.assertFalse((new / "static.json").exists())
        self.assertEqual(inbox.listing(self.db)[0]["retryState"], "running")
        (new / "static.json").write_text('{"findings":[]}')
        controller.update(self.db, 1, note="Review complete", phase="notify")
        inbox.sync(self.db, self.root, "C123")
        result = inbox.listing(self.db)[0]
        self.assertEqual((result["id"], result["attempt"], result["findings"]), (1, 2, 0))
        self.assertNotIn("retryState", result)

    def test_review_latest_preserves_draft_and_queues_fresh_commit(self):
        new_head = "a" * 40
        folder = self.root / "runs/1" / self.head / self.base
        (folder / "static.json").write_text(json.dumps({"findings": [
            {"path": "app.py", "line": 4, "side": "RIGHT", "body": "Old finding"}]}))
        with self.db:
            self.db.execute("UPDATE jobs SET phase='done',review_id='7' WHERE id=1")
        comment = {"path": "app.py", "line": 4, "body": "Old finding"}
        pr = {"state": "OPEN", "headRefOid": new_head, "baseRefOid": self.base, "title": "Review 1"}
        request = {"attempt": 0, "reviewedHead": self.head, "currentHead": new_head}
        with patch.object(github, "snapshot", return_value=pr), \
             patch.object(github, "saved_draft_comments", return_value=[comment]), \
             patch.object(github, "run") as writer:
            self.assertEqual(inbox.action(self.db, self.root, "head-status", 1)["currentHead"], new_head)
            inbox.action(self.db, self.root, "review-latest", 1, request)
            writer.assert_not_called()
        context = json.loads(inbox.refresh_context(self.root, 1, 1).read_text())
        self.assertEqual(context["pending"], [comment])
        self.assertEqual(context["findings"], [comment])
        self.assertEqual(inbox.listing(self.db)[0]["retryState"], "queued")
        row = self.db.execute("SELECT * FROM jobs WHERE id=1").fetchone()
        with patch.object(github, "checkout"):
            controller.prepare(self.db, self.root, row, pr)
        row = self.db.execute("SELECT * FROM jobs WHERE id=1").fetchone()
        self.assertEqual(json.loads((Path(row["folder"]) / "previous-findings.json").read_text()), context)

    def test_review_latest_rejects_changed_commit_and_unreadable_draft(self):
        new_head = "a" * 40
        request = {"attempt": 0, "reviewedHead": self.head, "currentHead": new_head}
        with self.db:
            self.db.execute("UPDATE jobs SET phase='done',review_id='7' WHERE id=1")
        with patch.object(github, "snapshot", return_value={"state": "OPEN", "headRefOid": "b" * 40}):
            with self.assertRaisesRegex(ValueError, "changed again"):
                inbox.action(self.db, self.root, "review-latest", 1, request)
        with patch.object(github, "snapshot", return_value={"state": "OPEN", "headRefOid": new_head}), \
             patch.object(github, "saved_draft_comments", side_effect=RuntimeError("offline")):
            with self.assertRaisesRegex(ValueError, "preserve"):
                inbox.action(self.db, self.root, "review-latest", 1, request)
        self.assertEqual(self.db.execute("SELECT phase,review_id FROM jobs WHERE id=1").fetchone()[:], ("done", "7"))

    def test_replace_outdated_draft_requires_unchanged_pending_comments(self):
        current_head = "a" * 40
        folder = self.root / "runs/1" / current_head / self.base / "retry-1"
        folder.mkdir(parents=True)
        original = {"path": "app.py", "line": 4, "body": "Original"}
        (folder / "previous-findings.json").write_text(json.dumps({"head": self.head, "pending": [original], "findings": [original]}))
        (folder / "static.json").write_text(json.dumps({"head": current_head, "status": "complete", "findings": []}))
        (folder / "smoke.json").write_text(json.dumps({"head": current_head, "status": "complete", "scenarios": []}))
        with self.db:
            self.db.execute("UPDATE jobs SET phase='done',head=?,folder=?,review_id=NULL WHERE id=1", (current_head, str(folder)))
            self.db.execute("UPDATE review_inbox SET payload=json_set(payload,'$.attempt',1,'$.findings',0) WHERE job_id=1")
            self.db.execute("INSERT INTO review_retries VALUES (1,1)")
            self.db.execute("INSERT INTO review_refreshes VALUES (1,1,?,'7',?)", (self.head,current_head))
        old = {"id": 7, "state": "PENDING", "commit_id": self.head, "user": {"login": "me"}, "body": "draft body"}
        def api(path, pages=False):
            return {"login": "me"} if path == "user" else [old]
        with patch.object(github, "snapshot", return_value={"state":"OPEN","headRefOid":current_head}), \
             patch.object(github, "api", side_effect=api), patch.object(github, "run") as mutation, \
             patch.object(github, "saved_draft_comments", return_value=[dict(original, body="Edited")]):
            with self.assertRaisesRegex(ValueError, "edited"):
                inbox.action(self.db, self.root, "replace-draft", 1, {"attempt":1})
            mutation.assert_not_called()
        with patch.object(github, "snapshot", return_value={"state":"OPEN","headRefOid":current_head}), \
             patch.object(github, "api", side_effect=api), patch.object(github, "run") as mutation, \
             patch.object(github, "saved_draft_comments", return_value=[original]):
            self.assertEqual(inbox.action(self.db, self.root, "replace-draft", 1, {"attempt":1})["pending"],0)
            mutation.assert_called_once_with("gh","api","--hostname","github.com","-X","DELETE","repos/org/test-inbox/pulls/101/reviews/7")
        self.assertEqual(json.loads((folder/"previous-findings.json").read_text())["previousReviewBody"],"draft body")


if __name__ == "__main__":
    unittest.main()
