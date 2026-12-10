import asyncio
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from ai_bridge.process_manager import run_process
from ai_bridge.workspace import prepare, review


def git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)


class ExecutionTests(unittest.IsolatedAsyncioTestCase):
    async def test_descendants_die_after_parent_and_timeout(self):
        async def no():
            return False
        with tempfile.TemporaryDirectory() as tmp:
            for timeout in (False, True):
                marker = Path(tmp) / str(timeout)
                child = "import time,pathlib; time.sleep(1.5); pathlib.Path(%r).write_text('alive')" % str(marker)
                parent = "import subprocess,sys,time; subprocess.Popen([sys.executable, '-c', %r]); %s" % (child, "time.sleep(10)" if timeout else "time.sleep(.2)")
                result = await run_process([sys.executable, "-c", parent], tmp, os.environ.copy(), None, .7 if timeout else 5, no, lambda _: None)
                self.assertEqual(result[3], "timed_out" if timeout else "completed")
                await asyncio.sleep(2)
                self.assertFalse(marker.exists())

    async def test_output_and_timeout(self):
        async def no():
            return False
        result = await run_process([sys.executable, "-c", "import sys; print(sys.stdin.read()); print('err', file=sys.stderr)"], Path.cwd(), os.environ.copy(), b"hello", 5, no, lambda _: None)
        self.assertEqual(result[0].strip(), "hello")
        self.assertEqual(result[1].strip(), "err")
        self.assertEqual(result[2:], (0, "completed"))
        result = await run_process([sys.executable, "-c", "import time; time.sleep(10)"], Path.cwd(), os.environ.copy(), None, .1, no, lambda _: None)
        self.assertEqual(result[3], "timed_out")

    def test_redact_headers_and_quoted_secrets(self):
        from ai_bridge.security import redact
        for sample in ('Authorization: Bearer topsecret', '{"password": "two words"}', 'Basic dG9wc2VjcmV0'):
            self.assertFalse(any(v in redact(sample) for v in ("topsecret", "two words", "dG9wc2VjcmV0")))

    async def test_cancel_and_bounded_output(self):
        async def yes():
            return True
        result = await run_process([sys.executable, "-c", "import time; time.sleep(10)"], Path.cwd(), os.environ.copy(), None, 5, yes, lambda _: None)
        self.assertEqual(result[3], "cancelled")
        async def no():
            return False
        result = await run_process([sys.executable, "-c", "print('a' * 2000000)"], Path.cwd(), os.environ.copy(), None, 10, no, lambda _: None)
        self.assertEqual(len(result[0]), 1024 * 1024)


class WorkspaceTests(unittest.TestCase):
    def test_staged_content_when_working_file_matches_base(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            root.mkdir()
            git(root, "init")
            git(root, "config", "user.email", "test@example.com")
            git(root, "config", "user.name", "Test")
            (root / "file.txt").write_text("base\n")
            (root / "deleted.txt").write_text("remove\n")
            git(root, "add", ".")
            git(root, "commit", "-m", "base")
            ws = prepare(root, "workspace_write", "agent", "stage", Path(tmp) / "trees")
            wd = Path(ws["cwd"])
            (wd / "file.txt").write_text("staged revision\n")
            (wd / "new.txt").write_text("staged new\n")
            (wd / ".env").write_text("password=private\n")
            git(wd, "add", "file.txt", "new.txt", ".env")
            git(wd, "rm", "deleted.txt")
            (wd / "file.txt").write_text("base\n")
            result = review(ws)
            self.assertIn("file.txt", result["staged_files"])
            self.assertIn("new.txt", result["staged_files"])
            self.assertIn("deleted.txt", result["staged_files"])
            self.assertIn("staged revision", result["staged_diff"])
            self.assertNotIn("staged revision", result["diff"])
            self.assertIn(".env", result["withheld_content"])
            self.assertNotIn("private", result["staged_diff"])
            git(root, "worktree", "remove", "--force", ws["worktree"])

    def test_reject_incomplete_name_status(self):
        from ai_bridge.workspace import _name_status
        with self.assertRaises(RuntimeError):
            _name_status("M\0file\0A\0")

    def test_non_git_read_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = prepare(Path(tmp), "read_only", "agent", "task", Path(tmp) / "unused")
            self.assertIsNone(ws["base_commit"])
            self.assertEqual(review(ws)["modified_files"], [])

    def test_isolation_and_review(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            root.mkdir()
            git(root, "init")
            git(root, "config", "user.email", "test@example.com")
            git(root, "config", "user.name", "Test")
            (root / "sub").mkdir()
            (root / "sub" / "base.txt").write_text("before\n")
            git(root, "add", ".")
            git(root, "commit", "-m", "base")
            (root / "sub" / "base.txt").write_text("user change\n")
            with self.assertRaises(ValueError):
                prepare(root, "workspace_write", "agent", "task", root / "nested")
            ws = prepare(root / "sub", "workspace_write", "agent", "task", Path(tmp) / "trees")
            self.assertTrue(ws["dirty_base"])
            self.assertEqual(Path(ws["cwd"]).name, "sub")
            wd = Path(ws["cwd"])
            self.assertEqual((wd / "base.txt").read_text(), "before\n")
            (wd / "base.txt").write_text("agent change\n")
            git(wd, "add", "base.txt")
            git(wd, "-c", "user.name=Test", "-c", "user.email=test@example.com", "commit", "-m", "agent commit")
            (wd / "new.txt").write_text("new content\n")
            (wd / ".env").write_text("SECRET_VALUE=private\n")
            result = review(ws)
            self.assertEqual(result["modified_files"], ["sub/base.txt"])
            self.assertEqual(result["added_files"], ["sub/.env", "sub/new.txt"])
            self.assertEqual(result["withheld_content"], ["sub/.env"])
            self.assertIn("new content", result["diff"])
            self.assertNotIn("private", result["diff"])
            self.assertEqual(len(result["commits"]), 1)
            self.assertEqual((root / "sub" / "base.txt").read_text(), "user change\n")
            git(root, "worktree", "remove", "--force", ws["worktree"])


if __name__ == "__main__":
    unittest.main()
