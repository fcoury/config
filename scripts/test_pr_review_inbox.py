import json
import os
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

    def test_cleanup_removes_registered_trees_only_for_finished_job(self):
        store = self.root / "repos/org/test-inbox"
        store.mkdir(parents=True)
        github.run("git", "init", store)
        github.run("git", "-C", store, "-c", "user.email=test@example.org", "-c", "user.name=test",
                   "-c", "commit.gpgsign=false", "commit", "--allow-empty", "-m", "fixture")
        run = self.root / "runs/1" / self.head / self.base
        for name in ("smoke-tree", "review-tree"):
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


if __name__ == "__main__":
    unittest.main()
