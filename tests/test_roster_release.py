import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import uuid
from unittest.mock import patch
import zipfile

import bridge_cli
from scripts import release


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.gettempdir()) / ("release " + uuid.uuid4().hex[:8])
        self.root.mkdir()
        self.addCleanup(shutil.rmtree, self.root)
        self.enterContext(patch.dict(os.environ, LOCALAPPDATA=str(self.root)))
        self.old = self.root / "portable"
        self.app = self.root / "CodexRoster"
        self.new = self.app / "versions/1.10.0"
        for folder, version in [(self.old, "1.9.9"), (self.new, "1.10.0")]:
            (folder / "ai_bridge").mkdir(parents=True)
            for name in ("CodexRoster.exe", "ai_bridge/__init__.py", "ai_bridge/server.py"):
                (folder / name).touch()
            (folder / "RosterVersion.txt").write_bytes(version.encode())
            (folder / "ai_bridge/cli.py").write_text(f"def main(): print('{version}')")
            shutil.copyfile(bridge_cli.__file__, folder / "bridge_cli.py")
        self.marker = self.app / "current.txt"
        self.marker.write_bytes(b"1.10.0")

    def run_cli(self, command):
        return subprocess.check_output([sys.executable, "-I", self.old / "bridge_cli.py", command],
                                       timeout=10).strip()

    def test_portable_only_and_fallback(self):
        self.assertEqual(self.run_cli("serve"), b"1.10.0")
        self.assertEqual(self.run_cli("setup"), b"1.9.9")
        (self.new / "bridge_cli.py").write_text("raise OSError()")
        self.assertEqual(self.run_cli("serve"), b"1.9.9")
        (self.old / "RosterVersion.txt").unlink()
        self.assertIsNone(bridge_cli.newer_server(self.old))

    def test_untrusted_marker_and_target(self):
        for value in (b"1.9.9", b"1.8.0", b"../1.10.0", b"1.10.0\n", b"01.10.0", b"\xff",
                      b"1.10.0:stream", b"2147483648.0.0"):
            self.marker.write_bytes(value)
            self.assertIsNone(bridge_cli.newer_server(self.old))
        self.marker.write_bytes(b"1.10.0")
        (self.new / "RosterVersion.txt").write_bytes(b"1.9.9")
        self.assertIsNone(bridge_cli.newer_server(self.old))
        (self.new / "RosterVersion.txt").write_bytes(b"1.10.0")
        (self.new / "CodexRoster.exe").unlink()
        self.assertIsNone(bridge_cli.newer_server(self.old))

    def test_archive_allowlist(self):
        source = self.root / "source"
        (source / "ai_bridge/providers").mkdir(parents=True)
        files = release.FILES + ["ai_bridge/claude_desktop.py", "ai_bridge/providers/example.py",
                                 "ai_bridge/agents.toml", "ai_bridge/providers/auth.json", "tests/result.py"]
        with zipfile.ZipFile(self.root / "head.zip", "w") as archive:
            for name in files:
                archive.writestr(name, "test")

        def git(command, *args):
            if command == "archive":
                shutil.copyfile(self.root / "head.zip", args[-2])
            return b""

        with patch.object(release, "git", git):
            source, modules = release.snapshot(self.root)
        self.assertEqual(modules, files[len(release.FILES):len(release.FILES) + 2])
        for name in release.BINARIES + ["test.exe", "credentials.json", ".venv/python.exe"]:
            path = source / "release/v1.7.0" / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"test")
        (source / "obj").mkdir()
        (source / "obj/RosterVersion.txt").write_bytes(b"1.7.0")
        package = self.root / "build.zip"
        release.package(source, modules, "1.7.0", package)
        with zipfile.ZipFile(package) as archive:
            self.assertCountEqual(archive.namelist(), release.BINARIES + ["RosterVersion.txt"] +
                                  release.FILES + modules)
        with patch.object(release, "git", return_value=b" M build.ps1"):
            with self.assertRaises(RuntimeError):
                release.snapshot(self.root)
