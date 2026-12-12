import asyncio
import unittest
from unittest.mock import AsyncMock, patch
from pathlib import Path
import tempfile

from ai_bridge.codex_quota import _parse, _sample, codex_quota, codex_quota_with_sample
from ai_bridge.profile_manager import Agent


class QuotaTests(unittest.TestCase):
    def test_multiple_buckets_and_windows(self):
        rows = _parse({"rateLimitsByLimitId": {
            "codex": {"primary": {"usedPercent": 25, "windowDurationMins": 300, "resetsAt": 1730947200},
                      "secondary": {"usedPercent": 100, "windowDurationMins": 10080}},
            "other": {"limitName": "Model", "primary": {"usedPercent": 42, "windowDurationMins": 60}}
        }})
        self.assertEqual([r["remaining"] for r in rows], [75, 0, 58])
        self.assertEqual([r["label"] for r in rows], ["5 小時", "每週", "Model（60 分鐘）"])
        self.assertTrue(rows[0]["reset"])
        self.assertEqual([(r["pool"], r["window"]) for r in rows[:2]],
                         [("codex", "five_hour"), ("codex", "weekly")])
        self.assertNotEqual(rows[2]["pool"], "codex")

    def test_invalid_percentage_is_unknown(self):
        for used in (-1, 101, True, float("nan"), None):
            row = _parse({"rateLimits": {"primary": {"usedPercent": used, "windowDurationMins": 300}}})[0]
            self.assertIsNone(row["remaining"])

    def test_missing_and_wrong_provider(self):
        self.assertIsNone(_parse({})[0]["remaining"])
        result = asyncio.run(codex_quota(Agent("x", "x", "gemini")))
        self.assertIsNone(result[0]["remaining"])

    def test_error_does_not_expose_exception(self):
        agent = Agent("a", "a", "codex", "codex", __import__("pathlib").Path("private"))
        with patch("ai_bridge.codex_quota.agent_env", side_effect=ValueError("secret")):
            rows = asyncio.run(codex_quota(agent))
        self.assertNotIn("secret", str(rows))

    def test_protocol_exchange_and_cleanup(self):
        class Input:
            def __init__(self): self.messages = []
            def write(self, data): self.messages.append(__import__("json").loads(data))
            async def drain(self): pass
        class Output:
            def __init__(self):
                self.lines = iter([b'{"id":1,"result":{}}\n',
                                   b'{"method":"notice"}\n',
                                   b'{"id":2,"result":{"rateLimits":{"primary":{"usedPercent":20,"windowDurationMins":300}}}}\n'])
            async def readline(self): return next(self.lines, b"")
        class Process:
            def __init__(self): self.stdin, self.stdout, self.returncode = Input(), Output(), None
            def kill(self): self.returncode = -1
            async def wait(self): return self.returncode
        proc = Process()
        agent = Agent("a", "a", "codex", "codex", Path("profile"))
        with tempfile.TemporaryDirectory() as tmp, patch("ai_bridge.codex_quota.agent_env", return_value={}), \
                patch("ai_bridge.codex_quota.config_root", return_value=Path(tmp)), \
                patch("ai_bridge.codex_quota.asyncio.create_subprocess_exec", new=AsyncMock(return_value=proc)):
            rows = asyncio.run(codex_quota(agent))
        self.assertEqual(rows[0]["remaining"], 80)
        self.assertEqual([m["method"] for m in proc.stdin.messages], ["initialize", "initialized", "account/rateLimits/read"])
        self.assertEqual(proc.returncode, -1)


    def test_weekly_sample_requires_valid_codex_window(self):
        result = {"rateLimits": {"planType": "plus", "secondary": {
            "windowDurationMins": 10080, "usedPercent": 20, "resetsAt": 1730947201}}}
        sample = _sample(result, "ACCOUNT")
        self.assertEqual(sample["account_id"], "ACCOUNT")
        self.assertFalse(sample["has_five_hour"])
        self.assertEqual(sample["remaining"], 80)
        self.assertIn(":01", sample["reset_at"])
        del result["rateLimits"]["secondary"]["resetsAt"]
        self.assertEqual(_sample(result, "ACCOUNT"), {**sample, "reset_at": None})
        for invalid in (None, True, float("nan"), 101):
            result["rateLimits"]["secondary"]["usedPercent"] = invalid
            self.assertIsNone(_sample(result, "ACCOUNT"))
        self.assertIsNone(_sample(result, ""))

    def test_five_hour_presence_is_scoped_to_codex_and_unknown_for_bad_slots(self):
        weekly = {"windowDurationMins": 10080, "usedPercent": 20, "resetsAt": 1730947201}
        result = {"rateLimitsByLimitId": {"codex": {"secondary": weekly},
                  "other": {"primary": {"windowDurationMins": 300}}}}
        self.assertIs(_sample(result, "id")["has_five_hour"], False)
        for slot, expected in (({"windowDurationMins": 300}, True),
                               ({"windowDurationMins": 1440}, False),
                               ({"windowDurationMins": "300"}, None),
                               ({}, None), ("invalid", None), (None, False)):
            result["rateLimitsByLimitId"]["codex"]["primary"] = slot
            self.assertIs(_sample(result, "id")["has_five_hour"], expected)

    def test_changed_identity_discards_sample_but_retains_rows(self):
        class Input:
            def write(self, data): pass
            async def drain(self): pass
        class Output:
            def __init__(self):
                self.lines = iter([b'{"id":1,"result":{}}\n', b'{"id":2,"result":{"rateLimits":{"secondary":{"usedPercent":20,"windowDurationMins":10080,"resetsAt":1730947201}}}}\n'])
            async def readline(self): return next(self.lines, b"")
        class Process:
            def __init__(self): self.stdin, self.stdout, self.returncode = Input(), Output(), None
            def kill(self): self.returncode = -1
            async def wait(self): return self.returncode
        agent = Agent("a", "a", "codex", "codex", Path("profile"))
        with tempfile.TemporaryDirectory() as tmp, patch("ai_bridge.codex_quota.agent_env", return_value={}), \
                patch("ai_bridge.codex_quota.config_root", return_value=Path(tmp)), \
                patch("ai_bridge.codex_quota.profile_id", side_effect=["one", "two"]), \
                patch("ai_bridge.codex_quota.asyncio.create_subprocess_exec", new=AsyncMock(return_value=Process())):
            rows, sample = asyncio.run(codex_quota_with_sample(agent))
        self.assertEqual(rows[0]["remaining"], 80)
        self.assertIsNone(sample)


if __name__ == "__main__":
    unittest.main()
