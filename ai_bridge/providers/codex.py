"""Codex exec with ChatGPT login and an explicit sandbox."""
import os
from pathlib import Path
import sys

from ._guard import reject_paths, windows_program_data
from ._output import json_objects, text_field


MODES = ("read_only", "workspace_write")
HELP = ["exec", "--help"]
RESUME_FLAGS = ("--ignore-user-config", "--ignore-rules", "--json", "--config")
LOGIN_STATUS = ["-c", 'cli_auth_credentials_store="file"', "login", "status"]
_DISABLED = (
    "hooks", "plugins", "apps", "remote_plugin", "computer_use", "browser_use",
    "browser_use_external", "browser_use_full_cdp_access",
    "in_app_browser", "skill_mcp_dependency_install", "request_permissions_tool",
    "mcp_2026_07_28", "multi_agent", "multi_agent_v2", "daemon_auto_start", "code_mode",
)


def supports(version, help_text):
    return all(flag in help_text for flag in (*RESUME_FLAGS, "--sandbox", "--skip-git-repo-check"))


def authentication(code, output):
    message = output.lower()
    if code == 0 and "logged in using chatgpt" in message:
        return "authenticated"
    if "not logged in" in message or "logged in using an api key" in message:
        return "required"
    return "unknown"


def validate_customizations(agent, workspace):
    if os.name == "nt":
        system = windows_program_data() / "OpenAI" / "Codex"
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Policies\OpenAI\Codex") as key:
                winreg.QueryValueEx(key, "RequirementsPath")
        except FileNotFoundError:
            pass
        else:
            raise ValueError("Codex has administrator-managed requirements")
    else:
        system = Path("/etc/codex")
    reject_paths(system, ("config.toml", "requirements.toml", "managed_config.toml", "hooks.json"), "Codex")
    if sys.platform == "darwin":
        reject_paths(Path("/Library/Managed Preferences"),
                     ("com.openai.codex.plist", f"{Path.home().name}/com.openai.codex.plist"), "Codex")
    if agent.profile_directory:
        reject_paths(agent.profile_directory, (".env", "requirements.toml", "managed_config.toml", "hooks.json"), "Codex")
    if workspace is None:
        return
    for directory in (workspace, *workspace.parents):
        if directory == Path.home() and directory != workspace:
            # The real home is not the provider's CODEX_HOME or a project.
            break
        reject_paths(directory, (".env", ".codex/.env", ".codex/config.toml", ".codex/hooks.json", ".codex/rules"), "Codex")
        if (directory / ".git").exists():
            break


def command(model, mode, session, prompt):
    sandbox = "read-only" if mode == "read_only" else "workspace-write"
    config = [
        'cli_auth_credentials_store="file"', 'forced_login_method="chatgpt"',
        'model_provider="openai"', 'approval_policy="never"', f'sandbox_mode="{sandbox}"',
        'web_search="disabled"', 'allow_login_shell=false', 'hooks={}', 'mcp_servers={}', 'plugins={}',
        'projects={}', 'sandbox_workspace_write.network_access=false',
        'sandbox_workspace_write.writable_roots=[]', 'sandbox_workspace_write.exclude_slash_tmp=true',
        'sandbox_workspace_write.exclude_tmpdir_env_var=true',
        *(f"features.{name}=false" for name in _DISABLED),
    ]
    if os.name == "nt":
        config.extend(('windows.sandbox="unelevated"', 'features.prefer_mxc=true'))
    args = ["exec", "--json", "--ignore-user-config", "--ignore-rules", "--skip-git-repo-check",
            "--sandbox", sandbox]
    for value in config:
        args.extend(("-c", value))
    if model:
        args.extend(("--model", model))
    if session:
        args.extend(("resume", session))
    return args + ["-"], prompt.encode("utf-8")


def parse(stdout):
    response = session = error = None
    completed = False
    for event in json_objects(stdout):
        match event.get("type"):
            case "thread.started":
                session = text_field(event.get("thread_id"))
            case "item.completed":
                item = event.get("item")
                if isinstance(item, dict) and item.get("type") == "agent_message":
                    response = text_field(item.get("text"))
            case "turn.completed":
                completed = True
                error = None
            case "turn.failed":
                error = event.get("error") or "The turn failed"
            case "error":
                error = event.get("message") or "The provider emitted an error"
    if not completed and not error:
        response = None
    return response, session, error
