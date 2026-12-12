import json
import os
from pathlib import Path
import sqlite3
import unittest
from unittest.mock import patch

from ai_bridge import routing, task_manager as tm
from ai_bridge.profile_manager import Agent


class ReadOnlyWorkspaceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        root = Path.cwd() / "fixture"
        self.project = root / "private-project"
        self.manager = object.__new__(tm.Manager)
        self.manager.root = root / "state"
        def mock(obj, name, value=None):
            return self.enterContext(patch.object(obj, name, return_value=value))

        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        mock(tm.Store, "db", db)
        self.manager.store = tm.Store(self.manager.root)
        self.enterContext(patch.object(Path, "resolve", lambda path, strict=False: path))
        mock(Path, "is_dir", True)
        mock(Path, "mkdir")
        self.enterContext(patch.object(os, "scandir"))
        self.enterContext(patch.dict(os.environ, {"CODEX_HOME": str(root / "home")}, clear=True))
        mock(Path, "home", root)
        agents = {p: Agent(p, p, p, executable="fixture") for p in ("antigravity", "claude")}
        mock(tm, "load_agents", agents)
        self.route = mock(routing, "resolve")
        mock(routing, "check_worker_budget")
        self.worker = mock(tm, "ensure_worker")
        mock(tm, "worktree_root", root)
        mock(tm, "agent_env", {})
        mock(tm.providers, "inspect_agent", dict(available=True, authentication="authenticated", modes=["read_only"]))
        mock(tm.providers, "validate_workspace")
        mock(tm.providers, "build_command", (["fixture"], "fixture"))
        mock(tm.providers, "command_env", {})
        self.run_process = mock(tm, "run_process")

    async def submit(self, provider, prompt="check"):
        self.route.return_value = dict(action="delegate", agent_id=provider)
        return await self.manager.route_task("gpt", prompt=prompt, working_directory=str(self.project))

    async def execute(self, ident):
        store = self.manager.store
        self.assertTrue(store.claim(ident))
        req = json.loads(store.row(ident)["request"])
        self.assertEqual(req["working_directory"], str(self.project))
        await tm.execute(store, self.manager.root, ident, req)
        return await self.manager.get_task_result(ident)

    def failures(self):
        def denied(path, strict=False):
            if strict and path == self.project:
                raise PermissionError(13, "denied", str(path))
            return path

        yield patch.object(Path, "resolve", denied)
        yield patch.object(os, "scandir", side_effect=PermissionError(str(self.project)))

    async def test_preview_and_directory_denial(self):
        for provider in ("antigravity", "claude"):
            for failure in self.failures():
                with self.subTest(provider=provider), failure:
                    self.assertTrue(self.project.is_dir())
                    self.assertNotIn("task_id", await self.submit(provider, None))
                    with self.assertRaisesRegex(ValueError, "working_directory") as error:
                        await self.submit(provider)
                    self.assertNotIn(str(self.project), str(error.exception))
        self.assertFalse(self.manager.store.pending())
        self.worker.assert_not_awaited()
        self.run_process.assert_not_awaited()

    async def test_access_revoked_after_submission(self):
        for provider in ("antigravity", "claude"):
            for failure in self.failures():
                ident = (await self.submit(provider))["task_id"]
                with failure:
                    result = await self.execute(ident)
                self.assertEqual(result["status"], "failed")
                self.assertEqual(result["error"]["kind"], "permission_denied")
                self.assertNotIn(self.project.name, json.dumps(result))
                self.assertTrue(all(result[k] is None for k in ("workspace", "exit_code", "session_id")))
        self.run_process.assert_not_awaited()
        self.assertFalse(self.manager.store.pending())

    async def test_empty_directory(self):
        for provider, output in (
            ("antigravity", {"event": "result", "result": {"status": "SUCCESS", "response": "ok"}}),
            ("claude", {"type": "result", "subtype": "success", "result": "ok"}),
        ):
            self.run_process.return_value = json.dumps(output), "", 0, "completed"
            result = await self.execute((await self.submit(provider))["task_id"])
            self.assertEqual((result["status"], result["final_response"]), ("completed", "ok"))
