"""Gemini CLI headless mode with a restricted tool configuration."""
import json
import os
from pathlib import Path
import sys

from ._guard import reject_paths, windows_program_data
from ._output import json_objects, text_field


MODES = ("read_only",)
HELP = ["--help"]
RESUME_FLAG = "--resume"
_NO_MCP = "ai-bridge-disabled-all-mcp"


def supports(version, help_text):
    return tuple(map(int, version)) >= (0, 32, 0) and all(flag in help_text for flag in
        ("--output-format", "--approval-mode", "--allowed-mcp-server-names", "--extensions"))


def _validate_settings(path):
    try:
        path.stat()
    except FileNotFoundError:
        return
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        tools = data.get("tools") or {}
        mcp = data.get("mcp") or {}
        if any(data.get(key) for key in ("mcpServers", "mcpServerCommand", "toolDiscoveryCommand", "toolCallCommand",
                                        "adminPolicyPaths", "policyPaths", "coreTools")) or any(
                tools.get(key) for key in ("discoveryCommand", "callCommand")) or mcp.get("serverCommand"):
            raise ValueError("Gemini CLI cannot isolate external tool configuration")
    except (ValueError, TypeError, AttributeError) as exc:
        raise ValueError("Gemini CLI cannot verify settings without external tools") from exc


def validate_customizations(agent, workspace):
    if any(os.environ.get(name) for name in ("GEMINI_CLI_SYSTEM_SETTINGS_PATH", "GEMINI_CLI_SYSTEM_DEFAULTS_PATH")):
        raise ValueError("Gemini CLI has administrator-managed settings")
    if os.name == "nt":
        system = windows_program_data() / "gemini-cli"
    elif sys.platform == "darwin":
        system = Path("/Library/Application Support/GeminiCli")
    else:
        system = Path("/etc/gemini-cli")
    reject_paths(system, ("settings.json", "system-defaults.json", "policies"), "Gemini CLI")
    home = agent.profile_directory or Path.home()
    _validate_settings(home / ".gemini" / "settings.json")
    reject_paths(home, (".env", ".gemini/.env", ".gemini/policies"), "Gemini CLI")
    if workspace is None:
        return
    for directory in (workspace, *workspace.parents):
        reject_paths(directory, (".env", ".gemini/.env", ".gemini/policies"), "Gemini CLI")
        _validate_settings(directory / ".gemini" / "settings.json")


def command(model, mode, session, prompt):
    args = ["--output-format", "stream-json", "--approval-mode", "default", "--extensions", "none",
            "--allowed-mcp-server-names", _NO_MCP]
    if model:
        args.extend(("--model", model))
    if session:
        args.extend((RESUME_FLAG, session))
    return args, prompt.encode("utf-8")


def parse(stdout):
    response = []
    session = error = None
    completed = False
    for event in json_objects(stdout):
        match event.get("type"):
            case "init":
                session = text_field(event.get("session_id"))
            case "message" if event.get("role") == "assistant":
                content = text_field(event.get("content"))
                if content is not None:
                    if event.get("delta"):
                        response.append(content)
                    else:
                        response = [content]
            case "result":
                completed = event.get("status") == "success"
                if not completed:
                    error = event.get("error") or event.get("status") or "The turn failed"
            case "error" if event.get("severity") == "error":
                error = event.get("message") or "The provider emitted an error"
    return ("".join(response) if completed else None), session, error
