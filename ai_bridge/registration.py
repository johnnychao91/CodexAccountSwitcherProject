"""Conservative, verified edits to the user's Codex MCP table."""
import hashlib
import json
import os
from pathlib import Path
import re
import tomllib

from .profile_manager import config_root, find_executable
from .setup import replace_file
from .task_manager import bridge_command

NAME = "local-ai-bridge"
CONFLICT = "Conflicting local-ai-bridge entry. Existing config.toml preserved."


def fingerprint(entry):
    return hashlib.sha256(json.dumps(entry, sort_keys=True).encode()).digest()


def owned(old, receipt):
    if set(old) != {"command", "args", "env"}:
        return False
    args = old["args"]
    if (not isinstance(args, list) or len(args) != 3 or args[0] != "-I" or args[2] != "serve"
            or not isinstance(args[1], str) or not isinstance(old["command"], str)):
        return False
    if receipt.exists() and receipt.read_bytes() == fingerprint(old):
        return True
    script = Path(args[1])
    python = Path(old["command"])
    if not script.is_absolute() or script.name != "bridge_cli.py" or not python.is_absolute():
        return False
    root = script.parent
    return (python == root / ".venv" / "Scripts" / "python.exe"
            and (not root.exists() or (root / "ai_bridge" / "agents.example.toml").is_file()))


def register():
    if not find_executable("codex"):
        raise ValueError("Install the native Codex CLI (codex.exe) first.")
    home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex").expanduser()
    if not home.is_absolute():
        raise ValueError("CODEX_HOME must be absolute")
    path = home / "config.toml"
    original = path.read_bytes() if path.exists() else None
    text = (original or b"").decode("utf-8")
    expected = tomllib.loads(text.removeprefix("\ufeff"))
    servers = expected.setdefault("mcp_servers", {})
    if not isinstance(servers, dict):
        raise ValueError(CONFLICT)
    command = bridge_command("serve")
    root = config_root()
    receipt = root / "registered-mcp.sha256"
    entry = {"command": command[0], "args": command[1:], "env": {"AI_BRIDGE_HOME": str(root)}}
    def quote(value):
        return json.dumps(value, ensure_ascii=False)

    lines = f'command = {quote(command[0])}\nargs = {quote(command[1:])}\n'
    if NAME not in servers:
        text += f'\n[mcp_servers.{NAME}]\n{lines}env = {{ AI_BRIDGE_HOME = {quote(str(root))} }}\n'
    else:
        old = servers[NAME]
        if not isinstance(old, dict) or old.get("enabled") is False or old.get("env") != entry["env"]:
            raise ValueError(CONFLICT)
        if not all(old.get(k) == v for k, v in entry.items()):
            if not owned(old, receipt):
                raise ValueError(CONFLICT)
            # Only touch a conventional table. Parse and compare the entire result below.
            header = re.search(r"(?m)^\[mcp_servers\.local-ai-bridge\][ \t]*\r?\n", text)
            if not header:
                raise ValueError(CONFLICT)
            tail = text[header.end():]
            next_table = re.search(r"(?m)^[ \t]*\[", tail)
            end = next_table.start() if next_table else len(tail)
            body = re.sub(r"(?m)^[ \t]*(?:command[ \t]*=[^\n]*|args[ \t]*=[ \t]*\[.*?\][ \t]*\r?$)\n?",
                          "", tail[:end], flags=re.S)
            text = text[:header.end()] + lines + body + tail[end:]
        else:
            entry = old
    servers[NAME] = entry
    if tomllib.loads(text.removeprefix("\ufeff")) != expected:
        raise ValueError(CONFLICT)
    backup = replace_file(path, text.encode("utf-8"), original)
    if set(entry) == {"command", "args", "env"}:
        replace_file(receipt, fingerprint(entry), receipt.read_bytes() if receipt.exists() else None)
    return {"registered": NAME, "backup": backup, "preserved_other_servers": sorted(set(servers) - {NAME})}
