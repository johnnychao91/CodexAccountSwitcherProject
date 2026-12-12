import base64
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from ai_bridge import profile_manager, roles, routing, task_manager


def fixture(home, subject, auth_claims=None):
    home.mkdir(parents=True, exist_ok=True)
    claims = {"sub": subject}
    if auth_claims is not None:
        claims["https://api.openai.com/auth"] = auth_claims
    payload = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
    tokens = {"id_token": "x." + payload + ".y", "account_id": "ws", "access_token": "abc", "refresh_token": "def"}
    (home / "auth.json").write_text(json.dumps({"tokens": tokens}))
    return hashlib.sha256((subject + "\nws").encode()).hexdigest().upper()


class ProfileMetadataTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_profile_metadata_preserves_id(self):
        for claims, plan in (({"chatgpt_plan_type": "plus"}, "plus"), (None, ""), ({}, ""),
                             ([], ""), ({"chatgpt_plan_type": 42}, "")):
            with self.subTest(claims=claims):
                expected = fixture(self.home, "b", claims)
                self.assertEqual(roles.profile_metadata(self.home), (expected, plan))
                self.assertEqual(roles.profile_id(self.home), expected)

    def test_invalid_profile_has_no_metadata(self):
        fixture(self.home, " ", {"chatgpt_plan_type": "plus"})
        for home in (None, self.home / "missing", self.home):
            self.assertEqual(roles.profile_metadata(home), ("", ""))
            self.assertEqual(roles.profile_id(home), "")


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
        self.real_status = routing.budget_status
        self.enterContext(patch.object(routing, "budget_status", AsyncMock(return_value={"Accounts": []})))
        self.enterContext(patch.object(routing, "_codex_image", AsyncMock(return_value=True)))

    async def test_budget_poll_and_wake_use_different_entrypoints(self):
        from ai_bridge import budget, codex_quota
        real_status = self.enterContext(patch.object(routing, "primary_quota", AsyncMock(return_value={})))
        self.enterContext(patch.object(codex_quota, "codex_quota_with_sample", AsyncMock(return_value=([], None))))
        # Exercise the real status function even though other routing tests mock it.
        with patch.object(budget, "wake", wraps=budget.wake) as wake:
            polled = await self.real_status()
            wake.assert_not_called()
            opened = await self.real_status(wake=True, rested=True)
            wake.assert_called_once_with(rested=True)
        self.assertTrue(all(row["Day"] == opened["Day"] for row in opened["Accounts"]))
        self.assertGreaterEqual(opened["Day"], polled["Day"])
        self.assertEqual(real_status.await_count, 2)

    async def test_new_install_prefers_secondary_without_saved_rules(self):
        self.assertEqual((await routing.resolve("gpt"))["agent_id"], "codex-secondary")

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

    async def test_daily_reserve_routes_to_physical_primary_and_only_roster_override_reopens(self):
        from datetime import datetime, timedelta, timezone
        reset = (datetime.now(timezone.utc) + timedelta(days=2) - timedelta(seconds=1)).isoformat()
        self.catalog["samples"] = {k: {"has_five_hour": False, "remaining": 12, "reset_at": reset, "account_id": account}
                                   for k, account in (("primary", self.a), ("codex-secondary", self.b))}
        secondary = "codex-secondary:gpt"
        settings = {"Image": "codex-secondary:image", "Rules": [
            {"Enabled": True, "Source": secondary, "Window": "weekly", "Operator": ">",
             "Percent": 0, "Target": secondary}]}
        await routing.page(json.dumps(settings))
        self.assertEqual((await routing.resolve("gpt"))["action"], "primary")
        with self.assertRaisesRegex(ValueError, "暫停"):
            await routing.resolve("gpt", secondary)
        agent = profile_manager.load_agents()["codex-secondary"]
        with self.assertRaisesRegex(ValueError, "暫停"):
            await routing.check_worker_budget(agent, refresh=False)
        ids = {"primary": self.a, "codex-secondary": self.b}
        rows = routing.account_states(ids, {k: k for k in ids}, {})
        self.assertTrue(rows[0]["Warn"])
        self.assertTrue(rows[1]["Paused"])
        with patch.object(routing, "budget_status", AsyncMock(return_value={"Accounts": rows})):
            self.assertEqual((await routing.resolve("image"))["action"], "primary_image_tool")
        request = {"Account": self.b, "Day": rows[1]["Day"]}
        self.assertTrue(routing.budget_action("budget-ack", request)["Ok"])
        self.assertEqual((await routing.resolve("gpt"))["action"], "primary")
        self.assertTrue(routing.budget_action("budget-allow", request)["Ok"])
        self.assertEqual((await routing.resolve("gpt"))["agent_id"], "codex-secondary")
        self.assertFalse(routing.budget_action("budget-allow", {**request, "Account": self.a})["Ok"])

    async def test_reset_action_follows_account_after_swap_and_rejects_stale_login(self):
        from datetime import datetime, timedelta, timezone
        from ai_bridge import budget
        future = datetime.now(timezone.utc) + timedelta(days=4)
        request = {"Account": self.b, "Day": budget.active_day(), "Window": "weekly", "ResetAt": future.isoformat()}
        self.assertTrue(routing.budget_action("budget-reset", request)["Ok"])
        ids = roles.signed_in(profile_manager.load_agents())
        samples = {"codex-secondary": {"account_id": self.b, "remaining": 12, "has_five_hour": False}}
        rows = routing.account_states(ids, roles.bindings({}, ids), samples)
        self.assertTrue(rows[1]["Paused"])
        self.assertIsNone(rows[0]["ResetSource"])
        routing.save(self.settings)
        rows = routing.account_states(ids, roles.bindings(self.settings, ids), samples)
        self.assertEqual((rows[0]["ResetSource"], rows[0]["Paused"]), ("manual", False))
        self.assertIsNone(rows[1]["EffectiveReset"])
        self.assertFalse(routing.budget_action("budget-reset", {**request, "Window": "bad"})["Ok"])
        self.assertTrue(routing.budget_action("budget-reset", {**request, "ResetAt": None})["Ok"])
        routing.save({"Image": "primary:image", "Rules": []})
        fixture(self.other, "replacement")
        self.assertFalse(routing.budget_action("budget-reset", request)["Ok"])

    async def test_duplicate_codex_profiles_share_physical_windows_and_reject_swaps(self):
        from ai_bridge import cli, codex_quota
        from types import SimpleNamespace
        agents = {name: SimpleNamespace(id=name, display_name="Same", provider="codex", enabled=True,
                                        profile_directory=self.other) for name in ("codex-secondary", "copy")}
        rows = codex_quota._parse({"rateLimits": {"primary": {"usedPercent": 4, "windowDurationMins": 300},
                                                   "secondary": {"usedPercent": 8, "windowDurationMins": 10080}}})
        with patch.object(cli, "load_agents", return_value=agents), patch.object(
                codex_quota, "codex_quota", AsyncMock(return_value=rows)):
            cards = await cli.quota_cards(overview=True)
            self.assertEqual(len(cards), 2)
            for card in cards:
                self.assertEqual([(r["Owner"], r["Pool"], r["Window"]) for r in card["Lines"]],
                                 [(self.b, "codex", "five_hour"), (self.b, "codex", "weekly")])
            async def swap(agent):
                fixture(self.other, agent.id)
                return rows
            with patch.object(codex_quota, "codex_quota", swap):
                self.assertTrue(all(not card["Lines"] for card in await cli.quota_cards(overview=True)))

    async def test_overview_and_planning_share_weekly_reset_and_revalidate_profile(self):
        from datetime import datetime, timedelta, timezone
        from ai_bridge import budget
        day = budget.active_day()
        request = {"Owner": self.b, "Agent": "codex-secondary", "Pool": "codex", "Window": "weekly",
                   "Day": day, "Role": "secondary", "ResetAt": (datetime.now(timezone.utc) + timedelta(days=3)).isoformat()}
        self.assertTrue(routing.quota_resets(request)["Ok"])
        self.assertEqual(budget.state(self.b, "secondary")["ResetSource"], "manual")
        self.assertTrue(routing.quota_resets({**request, "Agent": "", "Window": "five_hour"})["Ok"])
        self.assertEqual(len(routing.quota_resets()["Resets"]), 2)
        self.assertTrue(routing.budget_action("budget-reset", {"Account": self.b, "Day": day,
                                                              "Window": "weekly", "ResetAt": None})["Ok"])
        self.assertEqual([r["Window"] for r in routing.quota_resets()["Resets"]], ["five_hour"])
        routing.save(self.settings)
        self.assertFalse(routing.quota_resets(request)["Ok"])
        routing.save({"Image": "primary:image", "Rules": []})
        fixture(self.other, "replaced")
        self.assertFalse(routing.quota_resets(request)["Ok"])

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
