import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from ai_bridge import profile_manager as profiles


class ProfileTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "bridge"
        self.env = patch.dict(os.environ, {"AI_BRIDGE_HOME": str(self.root)}, clear=False)
        self.env.start()
        self.addCleanup(self.env.stop)

    def test_init_preserves_existing_configuration(self):
        path = profiles.init_config()
        path.write_text('[[agents]]\nid = "custom"\nprovider = "codex"\n', encoding="utf-8")
        profiles.init_config()
        self.assertIn('id = "custom"', path.read_text(encoding="utf-8"))

    def test_codex_file_store_and_environment(self):
        profiles.init_config()
        agent = profiles.load_agents()["codex-secondary"]
        with patch.dict(os.environ, {"OPENAI_API_KEY": "secret", "GOOGLE_API_KEY": "secret", "CODEX_HOME": "other"}):
            env = profiles.agent_env(agent)
        self.assertNotIn("OPENAI_API_KEY", env)
        self.assertNotIn("GOOGLE_API_KEY", env)
        self.assertEqual(env["AI_BRIDGE_WORKER_TASK"], "1")
        self.assertEqual(env["CODEX_HOME"], str(agent.profile_directory))
        for key in ("XDG_CACHE_HOME", "XDG_CONFIG_HOME", "XDG_STATE_HOME", "TMPDIR"):
            self.assertTrue(Path(env[key]).is_relative_to(agent.profile_directory))
        self.assertIn('cli_auth_credentials_store = "file"', (agent.profile_directory / "config.toml").read_text())

    def test_reject_shared_paths(self):
        path = profiles.init_config()
        path.write_text('[[agents]]\nid="a"\nprovider="codex"\nprofile_directory="' + str(self.root / "profiles" / "p").replace("\\", "\\\\") + '"\n[[agents]]\nid="b"\nprovider="codex"\nprofile_directory="' + str(self.root / "profiles" / "p" / "sub").replace("\\", "\\\\") + '"\n', encoding="utf-8")
        with self.assertRaises(ValueError):
            profiles.load_agents()

    def test_reject_existing_keyring_configuration(self):
        profiles.init_config()
        agent = profiles.load_agents()["codex-secondary"]
        agent.profile_directory.mkdir(parents=True)
        (agent.profile_directory / "config.toml").write_text('cli_auth_credentials_store = "auto"', encoding="utf-8")
        with self.assertRaises(ValueError):
            profiles.agent_env(agent)

    def test_google_uses_existing_home_without_api_secrets(self):
        profiles.init_config()
        agent = profiles.load_agents()["antigravity"]
        with patch.dict(os.environ, {"GOOGLE_API_KEY": "secret"}):
            env = profiles.agent_env(agent)
        self.assertIsNone(agent.profile_directory)
        self.assertNotIn("GOOGLE_API_KEY", env)
        self.assertNotIn("GEMINI_CLI_HOME", env)

    def test_reject_repository_root(self):
        with patch.dict(os.environ, {"AI_BRIDGE_HOME": str(profiles.REPO / "private")}):
            with self.assertRaises(ValueError):
                profiles.config_root()

    def test_reject_batch_executable(self):
        cmd = self.root / "gemini.cmd"
        cmd.parent.mkdir()
        cmd.write_text("test", encoding="utf-8")
        self.assertIsNone(profiles.find_executable("gemini", str(cmd)))

    def test_reject_primary_home_overlap(self):
        primary = self.root / "primary"
        with patch.dict(os.environ, {"CODEX_HOME": str(primary), "AI_BRIDGE_HOME": str(primary)}):
            with self.assertRaises(ValueError):
                profiles.config_root()

    def test_reject_wrong_field_types(self):
        path = profiles.init_config()
        path.write_text('[[agents]]\nid="a"\nprovider="codex"\nenabled="yes"\n', encoding="utf-8")
        with self.assertRaises(ValueError):
            profiles.load_agents()

    def test_reject_profile_symlink_to_primary(self):
        profiles.init_config()
        primary = Path(self.tmp.name) / "primary"
        primary.mkdir()
        link = self.root / "profiles" / "codex-secondary"
        try:
            link.symlink_to(primary, target_is_directory=True)
        except OSError:
            self.skipTest("Directory symlink creation unavailable")
        with patch.dict(os.environ, {"CODEX_HOME": str(primary)}):
            with self.assertRaises(ValueError):
                profiles.load_agents()


if __name__ == "__main__":
    unittest.main()
