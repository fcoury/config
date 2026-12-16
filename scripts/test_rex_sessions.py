"""Read-only regression tests for rex-sessions. No running Rex or Codex required."""

from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

loader = SourceFileLoader("rex_sessions", str(Path(__file__).with_name("rex-sessions")))
tool = module_from_spec(spec_from_loader(loader.name, loader))
loader.exec_module(tool)

A = "11111111-2222-3333-4444-555555555555"
B = "11111111-2222-3333-4444-666666666666"


class Recovery(unittest.TestCase):
    def test_only_the_save_process_is_recorded_as_its_parent_shell(self):
        pid = tool.os.getpid()
        info = {"foreground": {"name": "Python", "cwd": "/tmp", "pid": pid},
                "ancestors": [{"name": "fish"}]}
        with patch.object(tool, "block", side_effect=[info, info, {"records": []}]), \
             patch.object(tool.os, "getpgid", return_value=1):
            self.assertEqual(tool.inspect("a", {}), {"cwd": "/tmp", "program": "fish", "save_shell": True})
            info["foreground"]["pid"] = pid + 1
            self.assertEqual(tool.inspect("b", {}), {"cwd": "/tmp", "program": "Python"})

    def test_only_a_closed_save_shell_can_be_missing_from_a_split(self):
        w = {"id": "w", "label": "Code", "layout": {"split": {
            "direction": "horizontal", "ratio": 0.5,
            "before": {"block_id": "a"}, "after": {"block_id": "b"}}}}
        s = {"id": "s", "label": "Work", "windows": [w]}
        layer = {"layout": {"block_id": "a"}, "blocks": [{"block_id": "a"}]}
        live = {"s": {"windows": [{"window_id": "w", "layers": [layer]}]}}
        panes = {"a": {"codex": {}}, "b": {"save_shell": True}}
        with patch("builtins.print"), patch.object(tool, "api") as api:
            tool.rebuild(s, panes, live, {}, None, True)
            api.assert_not_called()
            panes["b"] = {"program": "Python"}
            with self.assertRaisesRegex(ValueError, "changed split layout"):
                tool.rebuild(s, panes, live, {}, None, True)

    def test_live_footer_ignores_old_resume_and_sidebar(self):
        text = (f"codex resume {A}\n\n› Ask Codex\n\n"
                f"model · {B[:24]}    │ other pane\n"
                f"  {B[24:]} · Main  │ {A}\n? for shortcuts │ esc close")
        self.assertEqual(tool.footer_id(text), B)
        self.assertIsNone(tool.footer_id(f"codex resume {A}\n› Ask Codex\n? for shortcuts"))

    def test_identical_titles_need_unique_reply(self):
        with tempfile.TemporaryDirectory() as d:
            db = sqlite3.connect(Path(d) / "state_5.sqlite")
            db.execute("CREATE TABLE threads(id, rollout_path, name, source, archived)")
            for tid, reply in [(A, "alpha " * 50), (B, "bravo " * 50)]:
                path = Path(d) / tid
                path.write_text(json.dumps({"type": "event_msg", "payload": {
                    "type": "task_complete", "last_agent_message": reply}}))
                db.execute("INSERT INTO threads VALUES(?, ?, 'Title', 'cli', 0)", (tid, str(path)))
            db.commit()
            db.close()
            title = "Title | project"
            self.assertEqual(tool.match_reply(d, title, "bravo\n" * 50), B)
            self.assertIsNone(tool.match_reply(d, title, "short"))
            self.assertIsNone(tool.match_reply(d, title, "alpha " * 50 + "bravo " * 50))

    def test_save_is_private_and_cannot_replace_existing_snapshot(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "backup"
            tool.write(path, {"first": 1})
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            with self.assertRaises(FileExistsError):
                tool.write(path, {"second": 2})
            self.assertEqual(tool.read(path), {"first": 1})

    def test_do_not_write_into_busy_shell_or_foreign_thread(self):
        def block(bid, method, **args):
            return {"process": {"foreground": {"pid": 1, "name": "fish"}},
                    "modes": {"screen": "primary", "modes": [{"number": 2004, "set": True}]}}[method]
        with patch.object(tool, "block", side_effect=block), patch.object(tool.os, "getpgid", return_value=1):
            with patch.object(tool, "screen", return_value="> $ git status"):
                with self.assertRaisesRegex(ValueError, "empty fish prompt"):
                    tool.recover("block", {}, {}, True, "resume")
            with patch.object(tool, "screen", return_value="> $"):
                self.assertEqual(tool.recover("block", {}, {}, False, "resume"), "would resume")
        with patch.object(tool, "block", return_value={"foreground": {"name": "codex"}}), \
             patch.object(tool, "inspect", return_value={"codex": {"id": A, "home": "/a"}}):
            with self.assertRaisesRegex(ValueError, "different thread"):
                tool.recover("block", {"id": B, "home": "/a"}, {}, True, "resume")

    def test_restored_layout_never_replays_programs(self):
        w = {"label": "Code", "layout": {"split": {
            "direction": "vertical", "ratio": 0.6123,
            "before": {"block_id": "a"}, "after": {"block_id": "b"}}}}
        panes = {i: {"program": "untrusted", "label": i, "cwd": "/" + i} for i in "ab"}
        result = tool.new_window(w, panes)["layout"]["split"]
        self.assertEqual(result["ratio"], 0.6123)
        self.assertEqual(result["after"]["block"]["options"], {"cwd": "/b"})
        self.assertEqual(tool.leaves(w), ["a", "b"])

    def test_unrelated_matching_label_is_not_a_restore_target(self):
        with self.assertRaisesRegex(ValueError, "unrelated session"):
            tool.rebuild({"id": "a", "windows": [], "label": "Work"}, {}, {"b": {"label": "Work"}},
                         {}, None, True)

    def test_control_characters_are_rejected(self):
        for s in ["one\ntwo", "one\rtwo", "one\x1btwo"]:
            with self.assertRaises(ValueError):
                tool.fish_quote(s)


if __name__ == "__main__":
    unittest.main()
