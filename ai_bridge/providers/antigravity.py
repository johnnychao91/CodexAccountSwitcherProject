"""Antigravity headless mode with explicit read-only permission rules."""
import json
from pathlib import Path

from ._output import json_objects, text_field


MODES = ("read_only",)
HELP = ["--help"]
RESUME_FLAG = "--conversation"
NEON_ORCHESTRATOR = "gemini-pro-orchestrator-neon"
NEON_PLANNER_NAME = "Gemini 4 Neon (XHigh)"
_PERMISSIONS = ("write_file(*)", "command(*)", "unsandboxed(*)", "mcp(*)",
                "read_url(*)", "execute_url(*)", "download_url(*)")


def supports(version, help_text):
    return tuple(map(int, version)) >= (1, 5, 3) and all(flag in help_text for flag in
        ("--mode", "--settings", "--sandbox", "--disable-slash-commands", "--input-format", "--output-format"))


def _read_config(path):
    try:
        path.stat()
    except FileNotFoundError:
        return {}
    try:
        raw = path.read_text(encoding="utf-8-sig")
        data = json.loads(raw) if raw.strip() else {}
    except (ValueError, UnicodeError) as exc:
        raise ValueError(f"Antigravity configuration cannot be checked: {path.name}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"Antigravity configuration cannot be checked: {path.name}")
    return data


def _validate_config_directory(path):
    mcp = _read_config(path / "mcp_config.json")
    servers = mcp.pop("mcpServers", {})
    if not isinstance(servers, dict) or any(
            not isinstance(server, dict) or server.get("disabled") is not True for server in servers.values()
    ) or any(mcp.values()):
        raise ValueError("Antigravity cannot isolate configured MCP servers")
    for name in ("hooks.json", "plugins.json", "environment.json", "sidecars.json"):
        if any(_read_config(path / name).values()):
            raise ValueError(f"Antigravity cannot isolate active customizations in {name}")
    for name in ("plugins", "sidecars"):
        directory = path / name
        try:
            if next(directory.iterdir(), None) is not None:
                raise ValueError(f"Antigravity cannot isolate installed {name}")
        except FileNotFoundError:
            pass


def validate_customizations(agent, workspace):
    home = agent.profile_directory or Path.home()
    global_root = home / ".gemini"
    for directory in (global_root / "config", global_root / "antigravity", global_root / "antigravity-cli"):
        _validate_config_directory(directory)
        config = _read_config(directory / "config.json")
        sidecars = config.get("sidecars", {})
        if not isinstance(sidecars, dict) or any(
                not isinstance(sidecar, dict) or sidecar.get("enabled") for sidecar in sidecars.values()
        ) or any(config.get(key) for key in ("personal_customization_dir", "mcpServers", "hooks")):
            raise ValueError("Antigravity cannot isolate active customizations in config.json")
        user_settings = config.get("userSettings", {})
        if not isinstance(user_settings, dict) or user_settings.get("enableAdc"):
            raise ValueError("Antigravity must use Google account sign-in")
    settings = _read_config(global_root / "antigravity-cli" / "settings.json")
    if settings.get("gcp") or settings.get("customModelsConfig") or settings.get("modelProvider"):
        raise ValueError("Antigravity must use a signed-in Google account without a custom cloud endpoint")
    status_line = settings.get("statusLine")
    if isinstance(status_line, dict) and status_line.get("command") and status_line.get("enabled", True):
        raise ValueError("Antigravity cannot isolate an active status line command")
    if workspace is None:
        return
    for directory in (workspace, *workspace.parents):
        for name in (".agents", ".agent", "_agents", "_agent", ".gemini"):
            _validate_config_directory(directory / name)
        config = _read_config(directory / ".gemini" / "config.json")
        if config.get("personal_customization_dir"):
            raise ValueError("Antigravity cannot isolate a custom workspace customization directory")
        if (directory / ".git").exists():
            break


def command(model, mode, session, prompt, *, planner=None):
    # Explicit denies still apply on hosts without the native terminal sandbox.
    settings = {"permissions": {"deny": list(_PERMISSIONS), "allow": [], "ask": []}}
    if planner:
        settings["orchestrator"] = {"planner": planner}
    args = ["--mode", "plan", "--sandbox", "--disable-slash-commands", "--settings", json.dumps(settings),
            "--input-format", "stream-json", "--output-format", "stream-json"]
    if model:
        args.extend(("--model", model))
    if session:
        args.extend((RESUME_FLAG, session))
    message = {"event": "user", "message": {"content": prompt}}
    return args, (json.dumps(message) + "\n").encode("utf-8")


def parse(stdout):
    result = next((event.get("result") for event in reversed(list(json_objects(stdout)))
                   if event.get("event") == "result"), None)
    if not isinstance(result, dict):
        return None, None, None
    status = result.get("status")
    if status != "SUCCESS" or result.get("error"):
        return None, None, result.get("error") or status
    return text_field(result.get("response")), text_field(result.get("conversation_id")), None
