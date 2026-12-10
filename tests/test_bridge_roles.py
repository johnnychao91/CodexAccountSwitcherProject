import base64
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from ai_bridge import profile_manager, roles, routing, task_manager


def fixture(home, subject):
    home.mkdir(parents=True, exist_ok=True)
    payload = base64.urlsafe_b64encode(json.dumps({"sub": subject}).encode()).decode().rstrip("=")
    tokens = {"id_token": "x." + payload + ".y", "account_id": "ws", "access_token": "abc", "refresh_token": "def"}
    (home / "auth.json").write_text(json.dumps({"tokens": tokens}))
    return hashlib.sha256((subject + "\nws").encode()).hexdigest().upper()


class RoleTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.project = base / "repo"
        self.project.mkdir()
        self.enterContext(patch.dict(os.environ, AI_BRIDGE_HOME=str(base / "private"), CODEX_HOME=str(base / "desktop")))
        profile_manager.init_config()
        self.other = profile_manager.load_agents()["codex-secondary"].profile_directory
        self.a, self.b = fixture(base / "desktop", "a"), fixture(self.other, "b")
        self.settings = {"PrimaryProfile": self.b, "SecondaryProfile": self.a, "Image": "primary:image", "Rules": []}
        self.catalog = {"Sources": [], "ImageOptions": [], "models": {}, "quotas": {}, "modes": {}}
        for role, pct in (("primary", 10), ("codex-secondary", 70)):
            key = role + ":gpt"
            self.catalog["Sources"].append({"Id": key, "Name": role, "Available": True})
            self.catalog["ImageOptions"].append({"Id": role + ":image", "Name": role, "Available": True})
            self.catalog["quotas"][key] = {"weekly": pct}
            self.catalog["models"][key] = None
            self.catalog["modes"][key] = ("read_only",)
        self.enterContext(patch.object(routing, "snapshot", AsyncMock(return_value=self.catalog)))
        self.enterContext(patch.object(routing, "_codex_image", AsyncMock(return_value=True)))

    async def test_existing_profiles_reverse_and_quota_travels_with_account(self):
        before = (self.other / "auth.json").read_bytes()
        data = await routing.page(json.dumps(self.settings))
        self.assertEqual(data["Error"], "")
        self.assertEqual(data["EffectivePrimary"], self.a)
        self.assertEqual(data["EffectiveSecondary"], self.b)
        self.assertNotIn("id_token", json.dumps(data))
        self.assertEqual((await routing.page())["Settings"], self.settings)
        m = task_manager.Manager()
        image = await m.route_task("image")
        self.assertEqual(image, {"target": "primary:image", "action": "delegate", "agent_id": "codex-secondary"})
        self.assertEqual((await m.route_task("image", "codex-secondary:image"))["action"], "primary_image_tool")
        self.assertEqual((await m.route_task("gpt"))["agent_id"], "codex-secondary")
        self.settings["Rules"] = [{"Enabled": True, "Source": "primary:gpt", "Window": "weekly", "Operator": ">",
                                   "Percent": 50, "Target": "codex-secondary:gpt"}]
        await routing.page(json.dumps(self.settings))
        self.assertEqual((await m.route_task("gpt"))["action"], "primary")
        self.assertEqual((self.other / "auth.json").read_bytes(), before)

    async def test_duplicate_missing_and_old_settings(self):
        original = {"Image": "primary:image", "Rules": []}
        routing.save(original)
        self.assertEqual((await routing.resolve("image"))["action"], "primary_image_tool")
        for other in (self.b, "", "missing"):
            saved = await routing.page(json.dumps({**self.settings, "SecondaryProfile": other}))
            self.assertTrue(saved["Error"])
            self.assertEqual(routing.read_settings(), original)
        routing.save(self.settings)
        fixture(self.other, "replacement")
        with self.assertRaises(ValueError):
            await routing.resolve("gpt")
        self.assertTrue((await routing.page())["Error"])
        self.assertEqual(routing.read_settings(), self.settings)

    async def test_replaced_login_cannot_run_queued_work(self):
        m = task_manager.Manager()
        routing.save(self.settings)
        info = {"available": True, "authentication": "authenticated", "modes": ["read_only"]}
        self.enterContext(patch.object(task_manager.providers, "inspect_agent", AsyncMock(return_value=info)))
        self.enterContext(patch.object(task_manager.providers, "validate_workspace"))
        self.enterContext(patch.object(task_manager, "ensure_worker", AsyncMock()))
        run = self.enterContext(patch.object(task_manager, "run_process", AsyncMock()))
        task = await m.route_task("gpt", prompt="test", working_directory=str(self.project))
        ident = task["task_id"]
        fixture(self.other, "replacement")
        m.store.claim(ident)
        await task_manager.execute(m.store, m.root, ident, json.loads(m.store.row(ident)["request"]))
        run.assert_not_awaited()
        self.assertEqual(m.store.row(ident)["status"], "failed")
        self.assertIn("account changed", m.store.row(ident)["result"])
