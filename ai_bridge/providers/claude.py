"""Claude Code print mode. Only explicit bridge context reaches the model."""
import json
import os
from pathlib import Path
import re
import sys

from ._guard import reject_paths, windows_program_data
from ._output import text_field

MODES = ("read_only",)
HELP = ["--help"]
LOGIN_STATUS = ["auth", "status", "--json"]
RESUME_FLAG = "--resume"
MODELS = ("sonnet", "opus", "haiku")
_FLAGS = ("--print", "--output-format", "--tools", "--permission-mode",
          "--strict-mcp-config", "--mcp-config", "--setting-sources", "--settings",
          "--disable-slash-commands", "--model")


def supports(version, help_text):
    return all(re.search(re.escape(flag) + r"\b", help_text) for flag in _FLAGS) and "dontAsk" in help_text


def authentication(code, output):
    try:
        status = json.loads(output)
    except (ValueError, RecursionError):
        return "unknown"
    if not isinstance(status, dict):
        return "unknown"
    if status.get("loggedIn") is False:
        return "required"
    if code == 0 and status.get("loggedIn") is True and status.get("authMethod", "claude.ai") == "claude.ai":
        return "authenticated"
    return "unknown"


def validate_customizations(agent, workspace):
    if os.name == "nt":
        root = Path(os.environ.get("ProgramFiles", os.path.join("C:", r"\Program Files"))) / "ClaudeCode"
        reject_paths(windows_program_data() / "ClaudeCode", ("managed-settings.json", "managed-mcp.json"), "Claude Code")
    elif sys.platform == "darwin":
        root = Path("/Library/Application Support/ClaudeCode")
    else:
        root = Path("/etc/claude-code")
    reject_paths(root, ("managed-settings.json", "managed-settings.d", "managed-mcp.json"), "Claude Code")


def command(model, mode, session, prompt):
    args = ["--print", "--output-format", "json", "--tools", "", "--permission-mode", "dontAsk",
            "--setting-sources", "", "--settings", '{"disableAllHooks":true,"autoMemoryEnabled":false}',
            "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}', "--disable-slash-commands"]
    if model:
        args.extend(("--model", model))
    if session:
        args.extend((RESUME_FLAG, session))
    return args, prompt.encode("utf-8")


def parse(stdout):
    try:
        event = json.loads(stdout)
    except (ValueError, RecursionError):
        return None, None, None
    if not isinstance(event, dict) or event.get("type") != "result":
        return None, None, None
    response = text_field(event.get("result"))
    if event.get("subtype") != "success" or event.get("is_error"):
        # A generic result can accompany a more specific login or quota error.
        detail = response or event.get("subtype") or "Claude failed"
        if event.get("errors"):
            detail = f"{detail} {event['errors']}"
        return None, None, detail
    return response, text_field(event.get("session_id")), None
