import contextlib
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import AsyncMock, patch

from ai_bridge import catalog, profile_manager as profiles, providers, routing, task_manager
from ai_bridge.security import private_file
from ai_bridge import claude_desktop as desktop

SESSION = "00000000-2222-3333-4444-555555555555"
FAKE = r"""
import json, os, sys
args = sys.argv[1:]
assert 'ANTHROPIC_API_KEY' not in os.environ and 'CLAUDE_CODE_OAUTH_TOKEN' not in os.environ
if args == ['--version']:
    print('2.1.99 (Claude Code)')
elif args == ['--help']:
    print('--print --output-format --model --resume --tools --permission-mode dontAsk --setting-sources --settings --strict-mcp-config --mcp-config --disable-slash-commands')
elif args == ['auth', 'status', '--json']:
    print(json.dumps(dict(loggedIn=True, authMethod='claude.ai', email='private@example.org')))
else:
    def option(key):
        return args[args.index(key)+1]
    assert '--print' in args and option('--output-format') == 'json'
    assert option('--permission-mode') == 'dontAsk' and option('--tools') == ''
    assert option('--setting-sources') == '' and '--disable-slash-commands' in args
    assert json.loads(option('--settings'))['disableAllHooks']
    assert '--strict-mcp-config' in args and json.loads(option('--mcp-config')) == {'mcpServers':{}}
    assert option('--model') == 'opus' and not any('bypass' in a.lower() for a in args)
    assert sys.stdin.buffer.read().decode() == '測試' and '測試' not in args
    sid = '00000000-2222-3333-4444-555555555555'
    if '--resume' in args:
        assert option('--resume') == sid
    print(json.dumps(dict(type='result', subtype='success', is_error=False, result='ok', session_id=sid)))
"""


class ClaudeTests(unittest.IsolatedAsyncioTestCase):
    agent = profiles.Agent("claude", "Claude Code", "claude", sys.executable)

    async def test_fake_cli_probe_dispatch_and_resume(self):
        def run(argv, env, stdin=None):
            result = subprocess.run([argv[0], "-I", "-c", FAKE, *argv[1:]], input=stdin,
                                    capture_output=True, env=env, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
            return result.returncode, result.stdout.decode()

        async def probe(argv, env, cwd):
            return run(argv, env)

        with patch.dict(os.environ, ANTHROPIC_API_KEY="secret", CLAUDE_CODE_OAUTH_TOKEN="secret"), \
                patch.object(providers, "_probe", probe), \
                patch.object(providers.claude, "validate_customizations"), \
                patch.object(providers.tempfile, "TemporaryDirectory", return_value=contextlib.nullcontext(".")):
            info = await providers.inspect_agent(self.agent)
            self.assertEqual(info["authentication"], "authenticated")
            self.assertNotIn("private@", str(info))
            self.assertTrue(info["resume"])
            for session in (None, SESSION):
                task_manager.require_mode(self.agent, info, "read_only", session)
                argv, stdin = providers.build_command(self.agent, "read_only", session, "測試", routed_model="opus")
                self.assertEqual("--resume" in argv, bool(session))
                code, out = run(argv, providers.command_env(self.agent, "read_only", profiles.agent_env(self.agent)), stdin)
                self.assertEqual(providers.parse_result("claude", out, "", code),
                                 dict(error=None, session_id=SESSION, final_response="ok"))

    async def test_catalog_rules_and_explicit_route(self):
        agents = {"claude": self.agent}
        probe = dict(available=True, modes=["read_only"], authentication="authenticated")
        with patch.object(catalog, "inspect_agent", return_value=probe), \
                patch.object(routing, "load_agents", return_value=agents), \
                patch.object(routing, "primary_quota", return_value={"windows": {"weekly": 30}}), \
                patch.object(routing.roles, "signed_in", return_value={}), \
                patch.object(routing, "read_settings", return_value={"Image": "primary:image", "Rules": []}):
            data = await routing.snapshot(agents)
            self.assertEqual(data["quotas"]["claude:opus"], {})
            self.assertEqual(len(data["ImageOptions"]), 1)
            self.assertEqual((await routing.resolve("gpt"))["action"], "primary")
            self.assertEqual((await routing.resolve("gpt", "claude:haiku"))["model"], "haiku")
            rule = dict(Enabled=True, Source="primary:gpt", Window="minimum", Operator=">", Percent=10, Target="claude:opus")
            settings = dict(Image="primary:image", Rules=[rule])
            self.assertEqual(routing.choose(routing.validate(settings, data), data)[0], "claude:opus")
            self.assertEqual(routing.choose(settings, data, "workspace_write")[0], routing.PRIMARY)
            rule["Source"] = "claude:opus"
            with self.assertRaises(ValueError):
                routing.validate(settings, data)
            probe["authentication"] = "unknown"
            with self.assertRaises(ValueError):
                await routing.resolve("gpt", "claude:sonnet")

    async def test_missing_executable_and_overview(self):
        from ai_bridge import cli
        missing = profiles.Agent("claude", "Claude Code", "claude")
        agents = {missing.id: missing}
        with patch.object(cli, "load_agents", return_value=agents), patch("ai_bridge.quota.google_quota") as google:
            cards = await cli.quota_cards(overview=True)
            self.assertEqual(cards[0]["Lines"], [])
            self.assertIn("找不到可用的 Claude Code", cards[0]["Note"])
            google.assert_not_called()
        data = await catalog.discover(agents)
        self.assertFalse(any(x["Available"] for x in data["Sources"]))
        self.assertFalse(any(x["CanLogin"] for x in data["Sources"]))

    async def test_bundled_cli_login_and_status(self):
        with patch.object(desktop, "bundled", return_value=True), patch.object(desktop, "trusted", return_value=True), \
                patch.object(providers.claude, "validate_customizations"), \
                patch.object(providers.tempfile, "TemporaryDirectory", return_value=contextlib.nullcontext(".")), \
                patch.object(providers, "_probe", side_effect=[
                    (0, "2.1.345 (Claude Code)"), (0, " ".join(providers.claude._FLAGS) + " dontAsk"),
                    (1, '{"loggedIn":false,"authMethod":"none"}')]):
            data = await catalog.discover({"claude": self.agent})
            source = data["Sources"][0]
            self.assertTrue(source["CanLogin"])
            self.assertFalse(source["Available"])
            self.assertIn("桌面版內建", source["Note"])
            self.assertIn("CLI 尚未登入", source["Note"])

    async def test_status_json_ignores_bom_and_stderr(self):
        process = AsyncMock(returncode=1)
        process.communicate.return_value = (b'\xef\xbb\xbf{"loggedIn":false,"authMethod":"none"}', b"warning")
        with patch.object(providers.asyncio, "create_subprocess_exec", return_value=process):
            result = await providers._probe(["claude.exe", "auth", "status", "--json"], {}, ".")
        self.assertEqual(providers.claude.authentication(*result), "required")

    def test_desktop_versions_signature_and_replacement(self):
        desktop._signed.cache_clear()
        self.addCleanup(desktop._signed.cache_clear)
        root = Path.cwd() / "Claude-Data/claude_pzs8sxrjxfjjc/claude-code"
        older = root / "2.1.99/a93061786b48/claude.exe"
        newest = root / "2.1.345/a93061786b48/claude.exe"
        entries = {root: [older.parents[1], newest.parents[1], root / "unrelated"],
                   older.parents[1]: [older.parent], newest.parents[1]: [newest.parent, newest.parents[1] / "nested"]}
        with patch.object(Path, "iterdir", autospec=True, side_effect=entries.__getitem__), \
                patch.object(desktop, "_plain", return_value=True), \
                patch.object(desktop, "_identity", return_value=(1,)) as identity:
            with patch.object(desktop, "_root", return_value=root), \
                    patch.object(desktop, "_signed", side_effect=lambda path, *_: path == older) as verify:
                self.assertEqual(desktop.discover(), str(older))
                self.assertEqual([call.args[0] for call in verify.call_args_list], [newest, older])
                verify.side_effect = None
                verify.return_value = False
                self.assertIsNone(desktop.discover())
                agent = profiles.Agent("claude", "Claude", "claude", str(older))
                with self.assertRaises(ValueError):
                    profiles.authenticate(agent)
                with self.assertRaises(ValueError):
                    providers.build_command(agent, "read_only", None, "test")
            with patch.object(desktop, "_root", return_value=root), \
                    patch.dict(os.environ, SystemRoot=str(Path.cwd())), patch.object(subprocess, "CREATE_NO_WINDOW", 0, create=True), \
                    patch.object(subprocess, "run") as run, patch.object(desktop.time, "monotonic", return_value=1):
                run.return_value = subprocess.CompletedProcess([], 0, stdout=b"verified\r\n")
                self.assertTrue(desktop.trusted(newest))
                self.assertTrue(desktop.trusted(newest))
                run.assert_called_once()
                identity.return_value = (2,)
                run.return_value = subprocess.CompletedProcess([], 1, stdout=b"")
                self.assertFalse(desktop.trusted(newest))
                self.assertEqual(run.call_count, 2)

    def test_native_install_path_and_path_fallback(self):
        home = Path.cwd() / "fake-home"
        native = home / ".local" / "bin" / ("claude.exe" if os.name == "nt" else "claude")
        fallback = home / "other" / native.name
        with patch.object(Path, "home", return_value=home), patch.object(profiles, "native_tool", return_value=str(fallback)), \
                patch.object(Path, "is_file", autospec=True, side_effect=lambda p: p in (native, fallback)) as exists:
            self.assertEqual(profiles._resolve_executable("claude"), str(native.resolve()))
            exists.side_effect = lambda p: p == fallback
            self.assertEqual(profiles._resolve_executable("claude"), str(fallback.resolve()))
            with patch.object(desktop, "discover", return_value="bundled") as discover:
                self.assertEqual(profiles._resolve_executable("claude"), str(fallback.resolve()))
                self.assertIsNone(profiles._resolve_executable("claude", str(home / "claude.cmd")))
                discover.assert_not_called()
                exists.side_effect = lambda p: False
                self.assertEqual(profiles._resolve_executable("claude"), "bundled")

    def test_login_and_errors(self):
        with patch.object(profiles, "_mkdir"), patch.object(profiles, "config_root", return_value=Path(".")), \
                patch.object(profiles.subprocess, "run") as run:
            profiles.authenticate(self.agent)
            self.assertEqual(run.call_args.args[0][1:], ["auth", "login"])
        auth = providers.claude.authentication
        self.assertEqual(auth(1, '{"loggedIn":false}'), "required")
        for raw in ('{}', 'broken', '{"loggedIn":true,"authMethod":"api_key"}'):
            self.assertEqual(auth(0, raw), "unknown")
        for message, kind in (("Please run /login", "authentication_required"), ("rate_limit", "rate_limited")):
            out = json.dumps(dict(type="result", subtype="success", is_error=True, result=message))
            result = providers.parse_result("claude", out, "", 1)
            self.assertEqual(result["error"]["kind"], kind)
            self.assertIsNone(result["final_response"])
        self.assertEqual(providers.parse_result("claude", "{}", "", 0)["error"]["kind"], "invalid_response")

    def test_read_only_and_private_files(self):
        for path in (".claude.json", ".claude/.credentials.json", ".credentials.json", ".claude.json.backup"):
            self.assertTrue(private_file(Path(path)))
        with self.assertRaises(ValueError):
            providers.build_command(self.agent, "workspace_write", None, "task")
        with self.assertRaises(ValueError):
            providers.build_command(self.agent, "read_only", "--continue", "task")
        self.assertFalse(providers.claude.supports(("2", "1", "0"), "--print --resume"))
