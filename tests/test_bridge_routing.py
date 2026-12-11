import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from ai_bridge import profile_manager, routing, task_manager
from ai_bridge.server import call

AGY = "antigravity:gpt"
CODEX = "codex-secondary:gpt"


def rule(source=AGY, target=AGY, **kwargs):
    return {"Enabled": True, "Source": source, "Window": "minimum", "Operator": ">",
            "Percent": 0, "Target": target, **kwargs}


class RoutingTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.project = Path(temp.name) / "project"
        self.project.mkdir()
        self.enterContext(patch.dict(os.environ, AI_BRIDGE_HOME=str(self.project.parent / "state")))
        profile_manager.init_config()
        self.manager = task_manager.Manager()
        self.data = {"ImageOptions": [{"Id": "primary:image"}, {"Id": "antigravity:image"}],
                     "Sources": [{"Id": k, "Name": k, "Available": True} for k in (AGY, CODEX, routing.PRIMARY)],
                     "models": {AGY: "gpt-5.1", CODEX: None},
                     "quotas": {AGY: {"five_hour": 25, "weekly": 5}, CODEX: {"weekly": 49}},
                     "modes": {routing.PRIMARY: ["read_only"], AGY: ["read_only"], CODEX: ["read_only", "workspace_write"]}}
        self.enterContext(patch.object(routing, "snapshot", AsyncMock(return_value=self.data)))
        self.settings = {"Image": "antigravity:image", "Rules": [rule(), rule(CODEX, CODEX)]}

    async def test_order_window_boundary_unknown_zero_and_mode(self):
        def pick():
            return routing.choose(self.settings, self.data)[0]
        self.assertEqual(pick(), AGY)
        self.assertEqual(routing.choose(self.settings, self.data, "workspace_write")[0], CODEX)
        first = self.settings["Rules"][0]
        first["Percent"] = 5
        self.assertEqual(pick(), CODEX)
        first["Operator"] = ">="
        self.assertEqual(pick(), AGY)
        first["Enabled"] = False
        self.assertEqual(pick(), CODEX)
        first.update(Enabled=True, Window="five_hour")
        self.data["quotas"][AGY]["weekly"] = 0
        self.assertEqual(pick(), CODEX)
        self.data["quotas"][AGY]["weekly"] = None
        self.data["quotas"][CODEX].clear()
        self.assertEqual(pick(), routing.PRIMARY)

    async def test_opus_fit_prefers_exact_model_and_otherwise_uses_secondary(self):
        opus = "antigravity:opus"
        self.data["Sources"].append({"Id": opus, "Name": "Opus", "Available": True})
        self.data["quotas"][opus] = {"five_hour": 85, "weekly": 95}
        self.data["models"][opus] = "claude-opus-5-5-medium"
        self.data["modes"][opus] = ["read_only"]
        self.settings["Rules"] = [rule(opus, opus, TaskFit="opus_preferred"), rule(CODEX, CODEX)]
        await routing.page(json.dumps(self.settings))
        async def preview(**args):
            return await call(self.manager, "route_task", {"kind": "gpt", **args})
        self.assertEqual((await preview())["agent_id"], "codex-secondary")
        self.assertEqual((await preview(task_fit="opus_preferred"))["model"], "claude-opus-5-5-medium")
        self.assertEqual((await preview(task_fit="opus_preferred", execution_mode="workspace_write"))["agent_id"], "codex-secondary")
        self.data["quotas"][opus]["weekly"] = 0
        self.assertEqual((await preview(task_fit="opus_preferred"))["agent_id"], "codex-secondary")
        self.assertTrue((await routing.page(json.dumps({**self.settings, "Rules": [rule(TaskFit="other")]})))["Error"])

    async def test_frontend_rules_preserve_coding_brief_and_match_only_frontend(self):
        key = "antigravity:orchestrator"
        self.data["Sources"].append({"Id": key, "Name": "Orchestrator (Carbon)", "Available": True})
        self.data["quotas"][key] = {"weekly": 99}
        self.data["models"][key] = "gemini-pro-orchestrator"
        self.data["modes"][key] = ["read_only"]
        self.settings["Rules"] = [rule(key, key, TaskFit="large_frontend"), rule(CODEX, CODEX)]
        saved = await routing.page(json.dumps(self.settings))
        self.assertIn("大型網頁前端", saved["Decision"])
        self.assertEqual((await self.manager.route_task("gpt"))["target"], CODEX)
        with patch.object(self.manager, "submit_task", AsyncMock(return_value={"task_id": "id"})) as submit:
            d = await self.manager.route_task("gpt", task_fit="large_frontend", prompt="Build the pages",
                                              working_directory=str(self.project))
            self.assertEqual(d["model"], "gemini-pro-orchestrator")
            self.assertIn("unified diffs", submit.call_args.args[1])
            self.assertIn("Build the pages", submit.call_args.args[1])

    async def test_neon_frontend_prompt_worker_and_followup(self):
        key = "antigravity:orchestrator-neon"
        model = "gemini-pro-orchestrator-neon"
        self.data["Sources"].append({"Id": key, "Name": "Orchestrator (Neon)", "Available": True})
        self.data["quotas"][key] = {"weekly": 99}
        self.data["models"][key] = model
        self.data["modes"][key] = ["read_only"]
        self.settings["Rules"] = [rule(key, key, TaskFit="large_frontend"), rule(CODEX, CODEX)]
        routing.save(self.settings)
        info = {"available": True, "modes": ["read_only"], "authentication": "unknown", "resume": True}
        self.enterContext(patch.object(task_manager.providers, "inspect_agent", AsyncMock(return_value=info)))
        self.enterContext(patch.object(task_manager, "ensure_worker", AsyncMock()))
        self.enterContext(patch.object(task_manager.providers, "validate_workspace"))
        self.enterContext(patch.object(task_manager, "agent_env", return_value={}))
        session = "12345678-1234-1234-1234-123456789012"
        result = json.dumps({"event": "result", "result": {"status": "SUCCESS", "response": "ok", "conversation_id": session}})
        run = self.enterContext(patch.object(task_manager, "run_process", AsyncMock(return_value=(result, "", 0, "completed"))))
        self.enterContext(patch.object(task_manager.providers, "_executable", return_value=["agy"]))
        route = await self.manager.route_task("gpt", task_fit="large_frontend", prompt="Build pages", working_directory=str(self.project))
        self.assertEqual(route["model"], model)
        store = self.manager.store
        ident = route["task_id"]
        request = json.loads(store.row(ident)["request"])
        self.assertIn("unified diffs", request["prompt"])
        self.assertTrue(store.claim(ident))
        await task_manager.execute(store, self.manager.root, ident, request)
        argv = run.call_args.args[0]
        self.assertEqual(argv[argv.index("--model") + 1], model)
        overrides = json.loads(argv[argv.index("--settings") + 1])
        self.assertEqual(overrides["orchestrator"], {"planner": "Gemini 4 Neon (XHigh)"})
        self.assertIn("write_file(*)", overrides["permissions"]["deny"])
        followup = await self.manager.send_message("antigravity", session, "continue")
        self.assertEqual(json.loads(store.row(followup["task_id"])["request"])["routed_model"], model)
        self.assertEqual((await self.manager.route_task("gpt", task_fit="large_frontend", execution_mode="workspace_write"))["target"], CODEX)

    async def test_save_reload_and_reject_invalid_without_overwrite(self):
        await routing.page(json.dumps(self.settings))
        self.assertEqual((await routing.page())["Settings"], self.settings)
        for bad in [rule(Percent=True), rule(Percent=float("nan")), rule(Percent=101), rule(Operator="eval"),
                    rule(Window="x"), rule(target="missing"), {"Enabled": False}]:
            result = await routing.page(json.dumps({**self.settings, "Rules": [bad]}))
            self.assertTrue(result["Error"])
            self.assertEqual(routing.read_settings(), self.settings)

    async def test_image_default_explicit_override_and_no_provider_substitution(self):
        self.assertEqual((await routing.resolve("image"))["action"], "primary_image_tool")
        routing.save(self.settings)
        self.assertEqual((await routing.resolve("image", "primary:image"))["action"], "primary_image_tool")
        with self.assertRaises(ValueError):
            await routing.resolve("image", "absent:image")
        with self.assertRaises(ValueError):
            await routing.resolve("image", mode="workspace_write")
        with patch.object(self.manager, "submit_task", AsyncMock(return_value={"task_id": "id"})) as submit:
            result = await call(self.manager, "route_task", {"kind": "image", "working_directory": str(self.project),
                                                            "prompt": "a blue shape"})
            self.assertEqual(result["agent_id"], "antigravity")
            self.assertIn("image generation", submit.call_args.args[1])
            self.assertEqual(submit.call_args.args[4], "read_only")

    async def test_no_gpt_model_despite_shared_quota(self):
        routing.save(self.settings)
        self.data["Sources"][0]["Available"] = False
        self.assertEqual((await routing.resolve("gpt"))["target"], CODEX)
        with self.assertRaises(ValueError):
            await routing.resolve("gpt", AGY)
        self.assertEqual((await routing.resolve("gpt", routing.PRIMARY))["action"], "primary")

    async def test_routed_model_reaches_worker_and_session_without_changing_profile(self):
        routing.save(self.settings)
        info = {"available": True, "modes": ["read_only"], "authentication": "unknown", "resume": True}
        self.enterContext(patch.object(task_manager.providers, "inspect_agent", AsyncMock(return_value=info)))
        self.enterContext(patch.object(task_manager, "ensure_worker", AsyncMock()))
        self.enterContext(patch.object(task_manager.providers, "validate_workspace"))
        self.enterContext(patch.object(task_manager, "agent_env", return_value={}))
        session = "12345678-1234-1234-1234-123456789012"
        result = json.dumps({"event": "result", "result": {"status": "SUCCESS", "response": "ok",
                                                            "conversation_id": session}})
        run = self.enterContext(patch.object(task_manager, "run_process", AsyncMock(return_value=(result, "", 0, "completed"))))
        self.enterContext(patch.object(task_manager.providers, "_executable", return_value=["agy"]))
        preview = await call(self.manager, "route_task", {"kind": "gpt"})
        self.assertNotIn("task_id", preview)
        route = await call(self.manager, "route_task", {"kind": "gpt", "prompt": "test",
                                                       "working_directory": str(self.project)})
        store = self.manager.store
        ident = route["task_id"]
        self.assertTrue(store.claim(ident))
        await task_manager.execute(store, self.manager.root, ident, json.loads(store.row(ident)["request"]))
        argv = run.call_args.args[0]
        self.assertEqual(argv[argv.index("--model") + 1], "gpt-5.1")
        old = await self.manager.send_message("antigravity", session, "continue")
        self.assertEqual(json.loads(store.row(old["task_id"])["request"])["routed_model"], "gpt-5.1")
        self.assertIsNone(profile_manager.load_agents()["antigravity"].model)
