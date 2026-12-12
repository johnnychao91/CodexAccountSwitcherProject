import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import uuid
import tomllib
import unittest
from unittest.mock import patch

from ai_bridge import portable, profile_manager, registration, routing, setup


class SetupTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.gettempdir()) / ("換機 測試 " + uuid.uuid4().hex[:8])
        self.root.mkdir()
        self.addCleanup(shutil.rmtree, self.root)
        self.home = self.root / "AI Bridge"
        (self.home / "profiles").mkdir(parents=True)
        self.config = self.root / "Codex" / "config.toml"
        self.enterContext(patch.dict(os.environ, LOCALAPPDATA=str(self.root),
                                     CODEX_HOME=str(self.config.parent), AI_BRIDGE_HOME=str(self.home)))
        for module in (profile_manager, portable, registration, routing):
            self.enterContext(patch.object(module, "config_root", return_value=self.home))
        self.enterContext(patch.object(registration, "find_executable", return_value="codex.exe"))
        self.enterContext(patch.object(profile_manager, "find_executable", return_value=None))
        self.enterContext(patch.object(profile_manager, "REPO", self.root / "package"))
        self.agents = setup.initialize()

    def test_repeat_and_layout(self):
        self.agents.write_bytes(b"# retain\n")
        self.assertEqual(setup.initialize().read_bytes(), b"# retain\n")
        dev = self.root / "release/v1.6.40/CodexRoster.exe"
        dev.parent.mkdir(parents=True)
        dev.touch()
        self.assertEqual(setup.roster_exe(self.root), dev)
        package = self.root / "CodexRoster.exe"
        package.touch()
        self.assertEqual(setup.roster_exe(self.root), package)

    def test_mcp_relocation(self):
        self.config.parent.mkdir()
        initial = b'# keep\r\n[mcp_servers.other]\r\ncommand="other"\r\n'
        self.config.write_bytes(initial)
        self.assertEqual(Path(registration.register()["backup"]).read_bytes(), initial)
        self.assertIsNone(registration.register()["backup"])
        old = self.config.read_bytes()
        new = self.root / "CodexRoster/versions/2.3.4/bridge_cli.py"
        with patch.object(registration, "bridge_command", return_value=[sys.executable, "-I", str(new), "serve"]):
            result = registration.register()
            self.assertEqual(Path(result["backup"]).read_bytes(), old)
            self.assertIsNone(registration.register()["backup"])
        self.assertTrue(self.config.read_bytes().startswith(initial))
        self.assertEqual(tomllib.loads(self.config.read_text(encoding="utf-8"))["mcp_servers"]
                         [registration.NAME]["args"][1], str(new))

    def test_legacy_and_conflict(self):
        self.config.parent.mkdir()
        old = self.root / "已移除"
        text = ('[mcp_servers.local-ai-bridge]\ncommand = ' + json.dumps(str(old / ".venv/Scripts/python.exe"))
                + '\nargs = [\n "-I",\n ' + json.dumps(str(old / "bridge_cli.py"), ensure_ascii=False)
                + ',\n "serve",\n]\n[mcp_servers.local-ai-bridge.env]\nAI_BRIDGE_HOME = '
                + json.dumps(str(self.home), ensure_ascii=False) + '\n[other]\nx=3\n')
        for changed in (text.replace('"-I"', '"-c"'), text.replace('command =', 'enabled = false\ncommand ='),
                        text.replace('AI_BRIDGE_HOME', 'OTHER')):
            self.config.write_bytes(changed.encode())
            with self.assertRaises(ValueError):
                registration.register()
            self.assertEqual(self.config.read_bytes(), changed.encode())
        self.config.write_bytes(text.encode())
        self.assertEqual(Path(registration.register()["backup"]).read_bytes(), text.encode())
        self.assertTrue(self.config.read_bytes().endswith(b"[other]\nx=3\n"))

    def test_preferences(self):
        local = self.home / "routing.json"
        out = self.root / "模型.json"
        settings = routing.read_settings()
        settings["Rules"][0]["Target"] = "claude:opus"
        routing.save(dict(settings, PrimaryProfile="secret", executable="secret"))
        portable.export_preferences(out)
        self.assertNotIn(b"secret", out.read_bytes())
        with self.assertRaises(FileExistsError):
            portable.export_preferences(out)
        routing.save(dict(settings, PrimaryProfile="local", Rules=[]))
        prior = local.read_bytes()
        valid = json.loads(out.read_bytes())
        for invalid in (dict(valid, PrimaryProfile="secret"), dict(valid, Image="C:/python.exe"),
                        dict(valid, Version=True), dict(valid, Rules=[dict(settings["Rules"][0], Token="secret")]),
                        dict(valid, Rules=[dict(settings["Rules"][0], Target="account:gpt")])):
            out.write_bytes(json.dumps(invalid).encode())
            with self.assertRaises(ValueError):
                portable.import_preferences(out)
            self.assertEqual(local.read_bytes(), prior)
        out.write_bytes(json.dumps(valid).encode())
        self.assertEqual(Path(portable.import_preferences(out)["backup"]).read_bytes(), prior)
        self.assertEqual(routing.read_settings(), dict(settings, PrimaryProfile="local"))

    def test_invalid_files_are_not_replaced(self):
        self.config.parent.mkdir()
        self.config.write_bytes(b"[invalid")
        with self.assertRaises(ValueError):
            registration.register()
        self.assertEqual(self.config.read_bytes(), b"[invalid")
        local = self.home / "routing.json"
        local.write_bytes(b"{invalid")
        source = self.root / "preferences.json"
        source.write_bytes(b'{"Version":1,"Rules":[],"Image":"primary:image"}')
        with self.assertRaises(ValueError):
            portable.import_preferences(source)
        self.assertEqual(local.read_bytes(), b"{invalid")
        local.unlink()
        for data in (b'{"Version":1,"Version":1,"Rules":[],"Image":"primary:image"}',
                     source.read_bytes() + b" " * 65536):
            source.write_bytes(data)
            with self.assertRaises(ValueError):
                portable.import_preferences(source)
            self.assertFalse(local.exists())

    @unittest.skipUnless(os.name == "nt", "Windows launcher")
    def test_packaged_menu(self):
        folder = self.root / "CodexRoster/versions/2.3.4"
        folder.mkdir(parents=True)
        for name in ("Setup-Roster.cmd", "bridge_cli.py", "pyproject.toml"):
            shutil.copy(setup.REPO / name, folder)
        shutil.copytree(setup.REPO / "ai_bridge", folder / "ai_bridge",
                        ignore=shutil.ignore_patterns("__pycache__"))
        # The restricted build sandbox places TEMP inside Git. Stub private storage
        # and provider discovery only in the temporary test package.
        with (folder / "ai_bridge/profile_manager.py").open("a", encoding="utf-8") as stream:
            stream.write('\ndef config_root(): return Path(os.environ["AI_BRIDGE_HOME"])\n'
                         'def find_executable(*args): return None\n')
        env = dict(os.environ, AI_BRIDGE_HOME=str(self.root / "全新 設定"))
        env.pop("AI_BRIDGE_WORKER_TASK", None)  # Simulate a desktop double click, quit immediately.
        (Path(env["AI_BRIDGE_HOME"]) / "profiles").mkdir(parents=True)
        for version in ("2.3.4", "2.3.5", "2.3.5"):
            if version != folder.name:
                folder = folder.rename(folder.with_name(version))
            result = subprocess.run(["cmd.exe", "/d", "/c", "Setup-Roster.cmd"], input=b"q\r\n",
                                    cwd=folder, env=env, capture_output=True, timeout=30)
            self.assertEqual(result.returncode, 0, (result.stdout, result.stderr))
            self.assertTrue((Path(env["AI_BRIDGE_HOME"]) / "agents.toml").is_file())
            pointer = self.root / "CodexRoster" / "bridge-python.txt"
            self.assertTrue(Path(pointer.read_text(encoding="utf-8")).is_file())
