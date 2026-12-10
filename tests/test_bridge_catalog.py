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
        self.assertEqual([x["Id"] for x in result["Sources"]], ["codex:gpt", "agy:gpt"])
        self.assertTrue(result["Sources"][0]["Available"])
        self.assertFalse(result["Sources"][1]["Available"])
        self.assertEqual(result["quotas"]["agy:gpt"], {"five_hour": 97.36, "weekly": None})
        self.assertEqual(result["quotas"]["codex:gpt"], {"five_hour": 25.0})
        self.assertTrue(result["ImageOptions"][1]["Available"])

    async def test_models_only_accept_exact_first_column_gpt(self):
        agent = Agent("agy", "Google", "antigravity", str(Path.cwd() / "agy.exe"))
        with patch("ai_bridge.catalog.agent_env", return_value={}), patch("ai_bridge.catalog.validate_workspace"), \
             patch("ai_bridge.catalog.run_process", AsyncMock(return_value=("claude-4 GPT\ngemini-2 gpt-fake\ngpt-5.1  GPT 5\n", "", 0, "completed"))):
            self.assertEqual(await _agy_model(agent), "gpt-5.1")
        with patch("ai_bridge.catalog.agent_env", return_value={}), patch("ai_bridge.catalog.validate_workspace"), \
             patch("ai_bridge.catalog.run_process", AsyncMock(return_value=("claude-4 GPT\n", "", 0, "completed"))):
            self.assertIsNone(await _agy_model(agent))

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

    async def test_disabled_profiles_do_not_probe(self):
        agent = Agent("off", "Off", "antigravity", enabled=False)
        with patch("ai_bridge.catalog.inspect_agent", AsyncMock()) as probe:
            result = await discover({agent.id: agent})
        probe.assert_not_awaited()
        self.assertFalse(result["Sources"][0]["Available"])
