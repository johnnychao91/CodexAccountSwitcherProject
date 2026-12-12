"""Offline Windows publisher. Run with py -3 -I scripts/release.py ..."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import shutil
import uuid
import zipfile

ROOT = Path(__file__).resolve().parents[1]
SITE = ROOT / "dist"
PUBLIC = "release-public-key.xml"
APPS = ("CodexRoster", "ManagedBridge", "DesktopRuntimeHost", "DesktopAppRelay")
BINARIES = [name + ext for name in APPS for ext in (".exe", ".exe.config")] + [
    "desktop-start.ps1", "codex-account-switcher-vscode.vsix"]
FILES = ["Setup-Roster.cmd", "bridge_cli.py", "pyproject.toml", "docs/roster-setup.md",
         "ai_bridge/agents.example.toml", "ai_bridge/providers/gemini-settings.json"]


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT)


def snapshot(work):
    commit = git("rev-parse", "--verify", "HEAD").decode().strip()
    if git("status", "--porcelain", "--untracked-files=all", "--ignore-submodules=none"):
        raise RuntimeError("Commit or remove outstanding changes before publishing")
    archive = work / "source.zip"
    git("archive", "--format=zip", "-o", str(archive), commit)
    source = work / "source"
    with zipfile.ZipFile(archive) as tree:
        tree.extractall(source)
        modules = [name for name in tree.namelist()
                   if re.fullmatch(r"ai_bridge/(?:providers/)?[A-Za-z_]\w*\.py", name, re.ASCII)]
    print("Source:", commit, flush=True)
    return source, modules


def powershell(source, script, *args):
    subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                    "-File", source / script, *args], cwd=source, check=True)


def package(source, modules, version, destination):
    release = source / "release" / ("v" + version)
    with zipfile.ZipFile(destination, "x", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for name in BINARIES:
            archive.write(release / name, name)
        archive.write(source / "obj/RosterVersion.txt", "RosterVersion.txt")
        for name in FILES + sorted(modules):
            archive.write(source / name, name)


def site_files(source, package_path, version):
    size = package_path.stat().st_size
    if not 0 < size <= 25 * 1024 * 1024:
        raise ValueError("Outside Worker static asset size limit")
    digest = hashlib.sha256(package_path.read_bytes()).hexdigest()
    page = (source / "deploy/index.html").read_text("utf-8")
    page = page.replace("@VERSION@", version).replace("@SHA256@", digest).replace(
        "@SIZE@", f"{size / 1048576:.1f} MiB")
    return {"index.html": page.encode(), "RosterIcon.ico": (source / "assets/RosterIcon.ico").read_bytes(),
            "_headers": (source / "deploy/_headers").read_bytes()}


def publish(source, modules, work, build):
    key = source / PUBLIC
    if not key.is_file():
        raise RuntimeError("No committed public key")
    output = work / "public" if build else SITE
    if build:
        if os.path.lexists(SITE):
            raise FileExistsError("Archive the existing dist directory first")
        output.mkdir()
    powershell(source, "build.ps1")
    version = (source / "obj/RosterVersion.txt").read_text("ascii")
    if not re.fullmatch(r"(?:0|[1-9][0-9]{0,9})(?:\.(?:0|[1-9][0-9]{0,9})){2}", version):
        raise ValueError("Invalid build version")
    path = output / f"CodexRoster-{version}.zip"
    args = ("-PublicKey", key, "-Directory", output, "-Version", version)
    if build:
        package(source, modules, version, path)
        powershell(source, "scripts/roster-sign.ps1", "-Action", "Sign", *args)
    assets = site_files(source, path, version)
    for name, data in assets.items():
        if build:
            (output / name).write_bytes(data)
        elif (output / name).read_bytes() != data:
            raise ValueError("Unexpected site content: " + name)
    if {p.name for p in output.iterdir()} != {*assets, path.name, "latest.json"}:
        raise ValueError("Unexpected deployment files")
    with zipfile.ZipFile(path) as archive:
        if sorted(archive.namelist()) != sorted(BINARIES + ["RosterVersion.txt"] + FILES + modules):
            raise ValueError("Unexpected ZIP entries")
    manifest = (output / "latest.json").read_bytes()
    if len(manifest) > 16384 or set(json.loads(manifest.decode("utf-8"))) != {
            "version", "size", "sha256", "signature"}:
        raise ValueError("Unexpected manifest")
    powershell(source, "scripts/roster-sign.ps1", "-Action", "Smoke", *args,
               "-SmokeRoot", work / "installed")
    if build:
        output.rename(SITE)  # On Windows, refuse an existing destination.
    print("Verified:", SITE / path.name)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["init-key", "package", "smoke"])
    command = parser.parse_args().command
    if os.name != "nt":
        parser.error("Windows required")
    work = ROOT / ("dist-stage-" + uuid.uuid4().hex[:12])
    work.mkdir()
    try:
        source, modules = snapshot(work)
        if command == "init-key":
            if (source / PUBLIC).exists() or os.path.lexists(ROOT / PUBLIC):
                raise FileExistsError(PUBLIC)
            powershell(source, "scripts/roster-sign.ps1", "-Action", "Initialize", "-PublicKey", ROOT / PUBLIC)
        else:
            publish(source, modules, work, command == "package")
    finally:
        shutil.rmtree(work)


if __name__ == "__main__":
    main()
