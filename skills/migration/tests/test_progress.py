"""Exercise recovery in fresh processes, without touching user repositories."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

HELPER = Path(__file__).resolve().parents[1] / "scripts/progress.py"
PLAN = {
    "source": "source-v1",
    "target": "Rust",
    "units": {"parse": [], "a": ["parse"], "b": ["parse"], "c": ["a"]},
    "pilot": ["parse"],
}


class ProgressTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.directory = self.root / "migration"
        self.state = self.directory / "PROGRESS.json"

    def cli(self, *args, plan=None, fails=False):
        before = self.state.read_bytes() if self.state.exists() else None
        result = subprocess.run(
            [sys.executable, "-IB", HELPER, *map(str, args)],
            input=json.dumps(plan),
            text=True,
            capture_output=True,
            cwd=self.root,
            timeout=10,
        )
        if fails or args[0] in ("status", "check-cutover"):
            self.assertEqual(before, self.state.read_bytes() if self.state.exists() else None)
        if fails:
            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn("Traceback", result.stderr)
            return
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def close_run(self, run, result="pass"):
        report = f"runs/{run['id']}.md"
        (self.directory / report).write_text(f"Test result for {run}")
        return self.cli("finish", run["id"], result, "--candidate", "abc", "--report", report)

    def pilot(self):
        self.cli("init", plan=PLAN)
        self.close_run(self.cli("start", "pilot")["active"])

    def test_no_writes_on_bad_plan_or_collision(self):
        self.cli("status", fails=True)
        for bad in (
            {"units": {"parse": ["x"]}},
            {"pilot": ["c"]},
            {"units": {"parse": ["x"], "x": ["parse"]}},
        ):
            self.cli("init", plan={**PLAN, **bad}, fails=True)
        self.assertFalse(self.directory.exists())
        self.directory.mkdir()
        keep = self.directory / "PLAN.md"
        keep.write_text("unrelated")
        self.cli("init", plan=PLAN, fails=True)
        self.assertEqual(keep.read_text(), "unrelated")

    def test_batch_cap_recovery_and_verification(self):
        self.cli("init", plan=PLAN)
        self.cli("start", "expand", fails=True)
        self.close_run(self.cli("start", "pilot")["active"], "revise")
        self.assertEqual(self.cli("status")["next"], "pilot")
        self.close_run(self.cli("start", "pilot")["active"])
        self.cli("start", "expand", "--batch-size", "0", fails=True)
        run = self.cli("start", "expand", "--batch-size", "1")["active"]
        self.assertEqual(run["units"], ["a"])
        self.cli("start", "expand", fails=True)
        self.assertEqual(self.cli("status")["active"], run)
        self.close_run(run)
        self.cli("start", "verify", fails=True)
        run = self.cli("start", "expand", "--batch-size", "20")["active"]
        self.assertEqual(run["units"], ["b", "c"])
        self.assertEqual(self.close_run(run)["next"], "verify")
        self.cli("start", "expand", fails=True)
        self.cli("check-cutover", "--candidate", "abc", fails=True)
        verified = self.close_run(self.cli("start", "verify")["active"])
        self.assertEqual((verified["next"], verified["verified"]), ("cutover", "abc"))
        self.cli("check-cutover", "--candidate", "other", fails=True)
        self.cli("check-cutover", "--candidate", "abc")
        rerun = self.cli("start", "verify")
        self.assertIsNone(rerun["verified"])
        stopped = self.close_run(rerun["active"], "stop")
        self.assertEqual(stopped["next"], "verify")
        self.assertIsNone(stopped["verified"])

    def test_resume_keeps_original_deadline(self):
        self.cli("init", plan=PLAN)
        self.cli("start", "pilot", "--minutes", "0", fails=True)
        first = self.cli("start", "pilot", "--minutes", 5)
        self.assertTrue(0 < first["remaining_seconds"] <= 300)
        state = json.loads(self.state.read_text())
        state["active"]["started"] = "2000-01-01T00:00:00+00:00"
        self.state.write_text(json.dumps(state))
        self.assertEqual(self.cli("status")["remaining_seconds"], 0)

    def test_reports_are_unique_and_bound_to_a_run(self):
        self.pilot()
        self.cli("start", "expand")
        (self.root / "outside").write_text("not a trial report")
        (self.directory / "empty").touch()
        for run, report in [
            (1, "runs/1.md"),
            (2, "runs/1.md"),
            (2, "empty"),
            (2, "../outside"),
            (2, "missing"),
            (2, "PROGRESS.json"),
        ]:
            self.cli("finish", run, "pass", "--candidate", "abc", "--report", report, fails=True)
        (self.directory / "runs/1.md").write_text("edited")
        self.assertEqual(self.cli("status")["changed_reports"], ["runs/1.md"])
        (self.directory / "runs/2.md").write_text("current report")
        self.cli("finish", 2, "pass", "--candidate", "abc", "--report", "runs/2.md", fails=True)
        self.assertEqual(
            self.cli("invalidate", "parse", "--reason", "new contract")["next"], "pilot"
        )
        self.assertIsNone(self.cli("status")["active"])

    def test_only_reopen_dependents_and_clear_stale_approval(self):
        self.pilot()
        run = self.cli("start", "expand", "--batch-size", 20)["active"]
        self.assertEqual(run["units"], ["a", "b"])
        self.close_run(run)
        self.close_run(self.cli("start", "expand")["active"])
        self.close_run(self.cli("start", "verify")["active"])
        (self.directory / "runs/4.md").unlink()
        status = self.cli("status")
        self.assertEqual(status["next"], "restore-evidence")
        self.assertIsNone(status["verified"])
        self.cli("check-cutover", "--candidate", "abc", fails=True)
        self.cli("invalidate", "unknown", "--reason", "bad unit", fails=True)
        status = self.cli("invalidate", "a", "--reason", "upstream change")
        self.assertEqual(status["completed"], 2)
        self.assertEqual(status["eligible"], ["a"])
        self.assertIsNone(status["verified"])
        self.assertEqual(self.close_run(self.cli("start", "expand")["active"])["eligible"], ["c"])


if __name__ == "__main__":
    unittest.main()
