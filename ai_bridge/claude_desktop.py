"""Discover only the signed CLI in Claude Desktop's Windows package."""
from functools import lru_cache
import os
from pathlib import Path
import re
import stat
import subprocess
import time


def _root():
    local = Path(os.environ.get("LOCALAPPDATA", ""))
    if os.name == "nt" and local.is_absolute():
        return local / "Claude-Data" / "claude_pzs8sxrjxfjjc" / "claude-code"


def bundled(path):
    root = _root()
    return root is not None and path.is_relative_to(root)


def _plain(path, directory=False):
    info = path.lstat()
    if getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        return False
    return stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode)


@lru_cache(maxsize=16)
def _signed(path, identity, window):
    # Pass the literal filename as data, never as PowerShell source.
    ps = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    script = r"""
    $ErrorActionPreference = 'Stop'
    $s = Get-AuthenticodeSignature -LiteralPath $env:BRIDGE_CLAUDE_EXE
    if ($s.Status -eq 'Valid' -and
        $s.SignerCertificate.Subject -cmatch '^CN="Anthropic, PBC", O="Anthropic, PBC"(,|$)') {
        'verified'
        exit 0
    }
    exit 1
    """
    try:
        result = subprocess.run(
            [ps, "-NoProfile", "-NonInteractive", "-Command", script],
            env={**os.environ, "BRIDGE_CLAUDE_EXE": str(path), "PSModulePath": str(ps.parent / "Modules")},
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW, timeout=15, check=False,
        )
        return result.returncode == 0 and result.stdout.strip() == b"verified"
    except (OSError, subprocess.TimeoutExpired):
        return False


def _identity(path):
    info = path.stat()
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def trusted(path):
    root = _root()
    if (root is None or path.parent.parent.parent != root or path.name.lower() != "claude.exe"
            or not re.fullmatch(r"[0-9a-fA-F]{12}", path.parent.name)
            or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", path.parent.parent.name)):
        return False
    try:
        if not all(_plain(p, True) for p in path.parents[:5]) or not _plain(path):
            return False
        identity = _identity(path)
        return _signed(path, identity, int(time.monotonic() // 300)) and identity == _identity(path)
    except (KeyError, OSError):
        return False


def discover():
    root = _root()
    if root is None:
        return None
    try:
        if not all(_plain(p, True) for p in (root.parent.parent, root.parent, root)):
            return None
        versions = [p for p in root.iterdir() if re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", p.name)]
        for version in sorted(versions, key=lambda p: tuple(map(int, p.name.split("."))), reverse=True):
            if _plain(version, True):
                for build in sorted(version.iterdir(), reverse=True):
                    candidate = build / "claude.exe"
                    if trusted(candidate):
                        return str(candidate)
    except OSError:
        pass
    return None
