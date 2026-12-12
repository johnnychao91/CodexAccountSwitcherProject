"""Absolute-path entry point for source and portable installs, including python -I."""
import os
import re
import runpy
import stat
import sys
from pathlib import Path


def _check(path, directory=False):
    info = path.lstat()
    if (getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            or not (stat.S_ISDIR if directory else stat.S_ISREG)(info.st_mode)):
        raise ValueError("Unexpected link or file type")


def _version(path):
    _check(path)
    with path.open("rb") as stream:
        value = stream.read(34).decode("ascii")
    if not re.fullmatch(r"[0-9]{1,10}\.[0-9]{1,10}\.[0-9]{1,10}", value):
        raise ValueError("Invalid version")
    parts = tuple(map(int, value.split(".")))
    if max(parts) > 2147483647 or ".".join(map(str, parts)) != value:
        raise ValueError("Noncanonical version")
    return parts


def newer_server(package):
    try:
        current = _version(package / "RosterVersion.txt")
        _check(package / "CodexRoster.exe")
        local = Path(os.environ.get("LOCALAPPDATA", ""))
        if (not local.is_absolute() or ".." in local.parts
                or (os.name == "nt" and not re.fullmatch("[A-Za-z]:", local.drive))):
            return None
        root = local / "CodexRoster"
        _check(root, True)
        target = _version(root / "current.txt")
        if target <= current:
            return None
        folder = root / "versions" / ".".join(map(str, target))
        for directory in (folder.parent, folder, folder / "ai_bridge"):
            _check(directory, True)
        for name in ("CodexRoster.exe", "bridge_cli.py", "ai_bridge/__init__.py",
                     "ai_bridge/cli.py", "ai_bridge/server.py"):
            _check(folder / name)
        if _version(folder / "RosterVersion.txt") == target:
            return folder / "bridge_cli.py"
    except (OSError, ValueError, RuntimeError):
        pass
    return None


if __name__ == "__main__":
    package = Path(__file__).resolve().parent
    if sys.argv[1:] == ["serve"]:
        entry = newer_server(package)
        if entry:
            # Keep MCP's original stdio and process lifetime. A successful CLI exits via SystemExit.
            original_path = sys.path[:]
            try:
                runpy.run_path(str(entry), run_name="__main__")
                raise SystemExit(0)
            except Exception:
                sys.path[:] = original_path
                for name in list(sys.modules):
                    if name == "ai_bridge" or name.startswith("ai_bridge."):
                        del sys.modules[name]
    sys.path.insert(0, str(package))
    from ai_bridge.cli import main

    raise SystemExit(main())
