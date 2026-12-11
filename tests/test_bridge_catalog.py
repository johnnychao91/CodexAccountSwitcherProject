import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from ai_bridge.catalog import _agy_model, discover
from ai_bridge.profile_manager import Agent


class CatalogTests(unittest.IsolatedAsyncioTestCase):
    async def test_sources_preserve_shared_quota_and_do_not_invent_gpt(self):
        agents = {a.id: a for a in [Agent("codex", "帳號", "codex"), Agent("agy", "Google", "antigravity"), Agent("gem", "Gemini", "gemini")]}
        quota = [{"label": "Claude and GPT models · Five Hour Limit Remaining", "remaining": 97.36},
                 {"label": "Claude and GPT models · Weekly Limit Remaining", "remaining": None},
                 {"label": "Gemini Models · Weekly", "remaining": 88}]
        with patch("ai_bridge.catalog.inspect_agent", AsyncMock(return_value={"available": True, "modes": ["read_only"]})), \
             patch("ai_bridge.catalog.codex_quota", AsyncMock(return_value=[{"label": "5 小時", "remaining": 25}])), \
             patch("ai_bridge.catalog.google_quota", AsyncMock(return_value=quota)), \
             patch("ai_bridge.catalog._agy_model", AsyncMock(return_value=None)):
            result = await discover(agents)
        self.assertEqual([x["Id"] for x in result["Sources"]], ["codex:gpt", "agy:gpt", "agy:opus", "agy:sonnet", "agy:orchestrator", "agy:orchestrator-neon"])
        self.assertTrue(result["Sources"][0]["Available"])
        self.assertFalse(result["Sources"][1]["Available"])
        self.assertEqual(result["quotas"]["agy:gpt"], {"five_hour": 97.36, "weekly": None})
        for kind in ("opus", "sonnet"):
            self.assertFalse(next(x for x in result["Sources"] if x["Id"] == "agy:" + kind)["Available"])
            self.assertIsNone(result["models"]["agy:" + kind])
            self.assertEqual(result["quotas"]["agy:" + kind], result["quotas"]["agy:gpt"])
        self.assertEqual(result["quotas"]["codex:gpt"], {"five_hour": 25.0})
        self.assertEqual(result["quotas"]["agy:orchestrator"], {"weekly": 88.0})
        self.assertEqual(result["quotas"]["agy:orchestrator-neon"], {"weekly": 88.0})
        self.assertFalse(result["Sources"][-1]["Available"])
        self.assertIsNone(result["models"]["agy:orchestrator"])
        self.assertTrue(result["ImageOptions"][1]["Available"])

    async def test_models_only_accept_exact_first_column(self):
        agent = Agent("agy", "Google", "antigravity", str(Path.cwd() / "agy.exe"))
        with patch("ai_bridge.catalog.agent_env", return_value={}), patch("ai_bridge.catalog.validate_workspace"), \
             patch("ai_bridge.catalog.run_process", AsyncMock(return_value=("claude-4 GPT\ngemini-2 gpt-fake\ngpt-5.1  GPT 5\nclaude-opus-5-5-low ignored\nclaude-opus-5-5-high ignored\nclaude-opus-5-5-medium Opus\nclaude-sonnet-5-5-medium Sonnet\ngemini-pro-orchestrator Carbon\ngemini-pro-orchestrator-neon Neon\ngemini-4-neon-xhigh Gemini 4 Neon (XHigh)\n", "", 0, "completed"))) as run:
            self.assertEqual(await _agy_model(agent), {"gpt": "gpt-5.1", "opus": "claude-opus-5-5-medium", "sonnet": "claude-sonnet-5-5-medium", "orchestrator": "gemini-pro-orchestrator", "orchestrator-neon": "gemini-pro-orchestrator-neon"})
            run.assert_awaited_once()
        with patch("ai_bridge.catalog.agent_env", return_value={}), patch("ai_bridge.catalog.validate_workspace"), \
             patch("ai_bridge.catalog.run_process", AsyncMock(return_value=("claude-4 claude-opus-5-5-medium\nclaude-sonnet-5-5-high Sonnet\nclaude-sonnet-5-5-medium-extra Sonnet\ngemini-pro-orchestrator-argon Argon\ngemini-4-neon-xhigh XHigh\n", "", 0, "completed"))):
            self.assertEqual(await _agy_model(agent), {"gpt": None, "opus": None, "sonnet": None, "orchestrator": None, "orchestrator-neon": None})

    async def test_neon_rule_requires_both_orchestrator_and_xhigh_planner(self):
        agent = Agent("agy", "Google", "antigravity", str(Path.cwd() / "agy.exe"))
        for single in ("gemini-4-neon-xhigh", "gemini-pro-orchestrator-neon"):
            with self.subTest(single=single), patch("ai_bridge.catalog.agent_env", return_value={}), \
                 patch("ai_bridge.catalog.validate_workspace"), patch("ai_bridge.catalog.run_process",
                 AsyncMock(return_value=(f"gemini-pro-orchestrator Carbon\n{single}\n", "", 0, "completed"))):
                models = await _agy_model(agent)
                self.assertEqual(models["orchestrator"], "gemini-pro-orchestrator")
                self.assertIsNone(models["orchestrator-neon"])

    async def test_confirmed_models_are_available_and_share_quota(self):
        agent = Agent("agy", "Google", "antigravity")
        models = {"gpt": "gpt-5.1", "opus": "claude-opus-5-5-medium", "sonnet": "claude-sonnet-5-5-medium", "orchestrator": "gemini-pro-orchestrator", "orchestrator-neon": "gemini-pro-orchestrator-neon"}
        quota = [{"label": "Claude and GPT models · Weekly Limit Remaining", "remaining": 42}, {"label": "Gemini Models · Weekly", "remaining": 75}]
        with patch("ai_bridge.catalog.inspect_agent", AsyncMock(return_value={"available": True, "modes": ["read_only"]})), \
             patch("ai_bridge.catalog.google_quota", AsyncMock(return_value=quota)), \
             patch("ai_bridge.catalog._agy_model", AsyncMock(return_value=models)):
            result = await discover({agent.id: agent})
        for kind, slug in models.items():
            source = next(x for x in result["Sources"] if x["Id"] == "agy:" + kind)
            self.assertTrue(source["Available"])
            self.assertTrue(source["Name"] and source["Note"])
            self.assertEqual(result["models"][source["Id"]], slug)
            self.assertEqual(result["quotas"][source["Id"]], {"weekly": 75.0 if kind in ("orchestrator", "orchestrator-neon") else 42.0})

    async def test_failures_are_localized_and_do_not_leak(self):
        agent = Agent("agy", "Google", "antigravity")
        with patch("ai_bridge.catalog.inspect_agent", AsyncMock(side_effect=ValueError("secret"))), \
             patch("ai_bridge.catalog.google_quota", AsyncMock(side_effect=ValueError("secret"))), \
             patch("ai_bridge.catalog._agy_model", AsyncMock(side_effect=ValueError("secret"))):
            result = await discover({agent.id: agent})
        self.assertNotIn("secret", str(result))
        self.assertFalse(result["Sources"][0]["Available"])
        self.assertEqual(result["quotas"]["agy:gpt"], {})

    async def test_codex_image_requires_enabled_feature_and_authenticated_profile(self):
        agent = Agent("other", "Other", "codex")
        info = {"available": True, "modes": ["read_only"], "authentication": "authenticated"}
        with patch("ai_bridge.catalog.inspect_agent", AsyncMock(return_value=info)), \
             patch("ai_bridge.catalog.codex_quota", AsyncMock(return_value=[])), \
             patch("ai_bridge.catalog._codex_image", AsyncMock(return_value=True)):
            result = await discover({agent.id: agent})
            self.assertEqual(result["ImageOptions"][1]["Id"], "other:image")
            info["authentication"] = "required"
            result = await discover({agent.id: agent})
            self.assertEqual(len(result["ImageOptions"]), 1)
            self.assertFalse(result["Sources"][0]["Available"])


    async def test_physical_sample_is_exposed_once(self):
        agent = Agent("secondary", "Secondary", "codex")
        sample = {"plan": "plus", "remaining": 50, "reset_at": "2026-12-12T00:00:01+00:00", "account_id": "ID"}
        with patch("ai_bridge.catalog.inspect_agent", AsyncMock(return_value={})), \
             patch("ai_bridge.catalog.codex_quota", AsyncMock(return_value=([{"label": "\u6bcf\u9031", "remaining": 50}], sample))) as read, \
             patch("ai_bridge.catalog._codex_image", AsyncMock(return_value=False)):
            result = await discover({agent.id: agent})
        read.assert_awaited_once()
        self.assertEqual(result["samples"], {"secondary": sample})
        self.assertEqual(result["quotas"]["secondary:gpt"], {"weekly": 50.0})

    async def test_disabled_profiles_do_not_probe(self):
        agent = Agent("off", "Off", "antigravity", enabled=False)
        with patch("ai_bridge.catalog.inspect_agent", AsyncMock()) as probe:
            result = await discover({agent.id: agent})
        probe.assert_not_awaited()
        self.assertFalse(result["Sources"][0]["Available"])
