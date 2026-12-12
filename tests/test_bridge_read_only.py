import hashlib
import json
from pathlib import Path
import shutil
import unittest
from unittest.mock import patch
from uuid import uuid4

from ai_bridge import catalog, providers, routing, server, task_manager as tasks
from ai_bridge.profile_manager import Agent


class FixtureManager(tasks.Manager):
    def __init__(self, root):
        self.root = root
        self.store = tasks.Store(root)


class ReadOnlyRouteTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        base = Path.cwd() / ("route-test-" + uuid4().hex)
        base.mkdir()
        self.addCleanup(shutil.rmtree, base)
        self.project = base / "project"
        self.project.mkdir()
        key = hashlib.sha256(str(self.project.resolve()).encode()).hexdigest()
        state = base / "state"
        (state / ("claude-text-" + key)).mkdir(parents=True)
        self.manager = FixtureManager(state)
        agents = {name: Agent(name, name, name, name + ".exe") for name in ("claude", "antigravity")}
        self.auth = "authenticated"

        async def inspect(agent):
            return dict(available=True, modes=["read_only"], version="2.1.345", bundled=True,
                        authentication=self.auth if agent.provider == "claude" else "unknown")

        for module in (routing, tasks):
            self.enterContext(patch.object(module, "load_agents", return_value=agents))
        for module in (catalog, providers):
            self.enterContext(patch.object(module, "inspect_agent", inspect))
        self.enterContext(patch.object(routing.roles, "signed_in", return_value={}))
        self.enterContext(patch.object(routing, "read_settings", return_value={"Rules": []}))
        self.enterContext(patch.object(routing, "primary_quota", return_value={}))
        self.enterContext(patch.object(catalog, "google_quota", return_value=[]))
        self.enterContext(patch.object(catalog, "_agy_model", return_value={"sonnet": "claude-sonnet-5-5-medium"}))
        self.enterContext(patch.object(providers, "validate_workspace"))
        self.enterContext(patch.object(providers.claude_desktop, "bundled", return_value=True))
        self.enterContext(patch.object(providers.claude_desktop, "trusted", return_value=True))
        self.enterContext(patch.object(tasks, "agent_env", return_value={}))
        self.enterContext(patch.object(tasks, "worktree_root", return_value=base / "trees"))
        self.worker = self.enterContext(patch.object(tasks, "ensure_worker"))
        self.run = self.enterContext(patch.object(tasks, "run_process"))

    async def route(self, provider, **kwargs):
        return await server.call(self.manager, "route_task", dict(
            kind="gpt", target=provider + ":sonnet", prompt="review",
            working_directory=str(self.project), **kwargs))

    async def execute(self, queued):
        store = self.manager.store
        ident = queued["task_id"]
        self.assertTrue(store.claim(ident))
        await tasks.execute(store, self.manager.root, ident, json.loads(store.row(ident)["request"]))
        return await server.call(self.manager, "get_task_result", {"task_id": ident})

    async def test_reject_before_queue_without_disclosing_input(self):
        (self.project / "hidden").write_bytes(b"x" * 131072)
        (self.project / "extra").write_bytes(b"x")
        (self.project / "binary").write_bytes(b"private\0")
        (self.project / "bad").write_bytes(b"private\xff")
        (self.project / "folder").mkdir()
        for paths, reason in [
            (["hidden", "extra"], r"\[1\].*128 KiB"), (["binary"], "NUL"), (["bad"], "UTF-8"),
            ([".env.hidden"], "sensitive"), (["../hidden"], "relative"),
            ([str(self.project / "hidden")], "relative"), (["missing"], "readable"),
            (["folder"], "regular"), (["hidden"] * 33, "32"), ([1], "32"),
        ]:
            for provider in ("antigravity", "claude"):
                with self.subTest(provider=provider, reason=reason):
                    with self.assertRaisesRegex(ValueError, reason) as error:
                        await self.route(provider, context_files=paths)
                    self.assertNotIn(str(self.project), str(error.exception))
                    self.assertNotRegex(str(error.exception), "hidden|private|missing|extra|folder")
        self.assertEqual(self.manager.store.listing(), [])
        self.worker.assert_not_awaited()

    async def test_worker_rechecks_after_submission(self):
        file = self.project / "hidden"
        file.write_bytes(b"x" * 131072)
        queued = await self.route("antigravity", context_files=["hidden"])
        file.unlink()
        result = await self.execute(queued)
        self.assertEqual(result["status"], "failed")
        self.assertNotIn("hidden", result["error"]["message"])
        self.run.assert_not_awaited()

    async def test_write_context_is_deferred_to_prepared_worktree(self):
        agent = Agent("writer", "Writer", "codex", modes=("workspace_write",))
        info = dict(available=True, modes=agent.modes, authentication="authenticated")
        with patch.object(tasks, "load_agents", return_value={agent.id: agent}), \
                patch.object(providers, "inspect_agent", return_value=info), \
                patch.object(routing, "check_worker_budget"), patch.object(tasks, "context") as context:
            queued = await self.manager.submit_task(agent.id, "edit", str(self.project), "test",
                                                    "workspace_write", context_files=["at-head"])
            context.assert_not_called()
            request = json.loads(self.manager.store.row(queued["task_id"])["request"])
            self.assertEqual(request["context_files"], ["at-head"])

    async def test_explicit_model_to_result(self):
        (self.project / "note").write_bytes(b"sample password=private")
        for name, model, output in [
            ("antigravity", "claude-sonnet-5-5-medium", dict(event="result", result=dict(status="SUCCESS", response="ok"))),
            ("claude", "sonnet", dict(type="result", subtype="success", is_error=False, result="ok")),
        ]:
            self.run.return_value = json.dumps(output), "", 0, "completed"
            result = await self.execute(await self.route(name, context_files=["note"]))
            self.assertEqual((result["agent_id"], result["status"], result["final_response"]), (name, "completed", "ok"))
            argv, cwd, _, stdin = self.run.await_args.args[:4]
            self.assertEqual(argv[argv.index("--model") + 1], model)
            self.assertEqual(cwd == self.project, name == "antigravity")
            self.assertIn(b"sample", stdin)
            self.assertNotIn(b"private", stdin)

    async def test_login_and_mode_fail_closed(self):
        for name in ("claude", "antigravity"):
            with self.assertRaisesRegex(ValueError, "execution mode"):
                await self.route(name, execution_mode="workspace_write")
        for self.auth in ("required", "unknown"):
            with self.assertRaisesRegex(ValueError, "Claude Code unavailable"):
                await self.route("claude")
        self.worker.assert_not_awaited()

    async def test_provider_errors_do_not_retry_or_return_partial_output(self):
        for name, output, kind in [
            ("claude", dict(type="result", subtype="success", is_error=True,
                            result="private", errors=["credit balance is too low"]), "rate_limited"),
            ("claude", {}, "invalid_response"),
            ("antigravity", dict(event="result", result=dict(response="private")), "invalid_response"),
        ]:
            self.run.reset_mock()
            self.run.return_value = json.dumps(output), "", 0, "completed"
            result = await self.execute(await self.route(name))
            self.run.assert_awaited_once()
            self.assertEqual(result["status"], "failed")
            self.assertEqual(result["error"]["kind"], kind)
            self.assertIsNone(result["final_response"])
            self.assertNotIn("private", str(result["error"]))
