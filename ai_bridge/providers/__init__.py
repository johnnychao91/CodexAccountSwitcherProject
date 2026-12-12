"""Command-line adapters for signed-in agents."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
import re
import tempfile

from . import antigravity, claude, codex, gemini
from .. import claude_desktop


_PROVIDERS = {"claude": claude, "codex": codex, "antigravity": antigravity, "gemini": gemini}
_SESSION = re.compile(r"[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}", re.I)
_VERSION = re.compile(r"\b(\d+)\.(\d+)\.(\d+)(?:[-+][\w.-]+)?\b")


def _executable(agent):
    if not agent.executable:
        raise FileNotFoundError(f"No executable found for {agent.id}")
    executable = Path(agent.executable)
    if agent.provider == "claude" and claude_desktop.bundled(executable) and not claude_desktop.trusted(executable):
        raise ValueError("Unverified Claude Desktop CLI")
    if executable.suffix.lower() in {".cmd", ".bat", ".ps1"}:
        raise ValueError("Shell wrappers cannot be used as provider executables")
    if agent.provider == "gemini" and executable.suffix.lower() in {".js", ".mjs"}:
        from ..profile_manager import native_tool
        node = native_tool("node")
        if not node:
            raise FileNotFoundError("Node.js is required to run Gemini CLI")
        return [node, str(executable)]
    return [str(executable)]


def build_command(agent, mode: str, session_id: str | None, prompt: str, *, routed_model=None):
    adapter = _PROVIDERS[agent.provider]
    if mode not in adapter.MODES:
        raise ValueError(f"{agent.provider} does not support {mode}")
    if session_id is not None and not _SESSION.fullmatch(session_id):
        raise ValueError("The provider session ID must be a UUID")
    model = routed_model or agent.model
    if model and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_. /:-]{0,127}", model):
        raise ValueError("Invalid model name")
    if adapter is antigravity and routed_model == antigravity.NEON_ORCHESTRATOR:
        args, stdin = adapter.command(model, mode, session_id, prompt, planner=antigravity.NEON_PLANNER_NAME)
    else:
        args, stdin = adapter.command(model, mode, session_id, prompt)
    return _executable(agent) + args, stdin


def command_env(agent, mode: str, env: dict[str, str]) -> dict[str, str]:
    if mode not in _PROVIDERS[agent.provider].MODES:
        raise ValueError(f"{agent.provider} does not support {mode}")
    env = {key: value for key, value in env.items()
           if not key.upper().startswith(("ANTHROPIC_", "CLAUDE_CODE_OAUTH_TOKEN"))
           and key.upper() not in {"OPENAI_API_KEY", "CODEX_API_KEY", "OPENAI_BASE_URL",
                                  "GEMINI_API_KEY", "GOOGLE_API_KEY", "GOOGLE_APPLICATION_CREDENTIALS",
                                  "GOOGLE_GENAI_USE_VERTEXAI", "GOOGLE_VERTEX_BASE_URL",
                                  "GOOGLE_GEMINI_BASE_URL", "GOOGLE_CLOUD_PROJECT", "GOOGLE_CLOUD_PROJECT_ID",
                                  "GOOGLE_CLOUD_LOCATION", "NODE_OPTIONS"}}
    if agent.provider == "gemini":
        settings = Path(gemini.__file__).with_name("gemini-settings.json")
        if not settings.is_file():
            raise ValueError("Gemini's restricted system settings are missing")
        env["GEMINI_CLI_SYSTEM_SETTINGS_PATH"] = str(settings)
    return env


def validate_workspace(agent, workspace: Path) -> None:
    _PROVIDERS[agent.provider].validate_customizations(agent, workspace)


async def _probe(argv, env, cwd):
    try:
        process = await asyncio.create_subprocess_exec(*argv, cwd=cwd, env=env,
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    except OSError:
        return -1, ""
    try:
        stdout, stderr = await asyncio.wait_for(process.communicate(), timeout=8)
    except (TimeoutError, asyncio.CancelledError) as exc:
        if process.returncode is None:
            try:
                process.kill()
            except ProcessLookupError:
                pass
        await process.communicate()
        if isinstance(exc, asyncio.CancelledError):
            raise
        return -1, ""
    if argv[1:] == claude.LOGIN_STATUS:
        return process.returncode, stdout.decode("utf-8-sig", errors="replace")
    return process.returncode, (stdout + b"\n" + stderr).decode("utf-8", errors="replace")


async def inspect_agent(agent) -> dict:
    from ..profile_manager import agent_env

    result = {"available": False, "version": None, "authentication": "unknown", "modes": [], "resume": False}
    if agent.provider == "claude" and not agent.executable:
        return {**result, "missing": True, "reason": "No supported Claude Code executable found"}
    try:
        executable = _executable(agent)
        env = command_env(agent, "read_only", agent_env(agent))
    except (OSError, ValueError) as error:
        return {**result, "reason": str(error)}

    adapter = _PROVIDERS[agent.provider]
    if adapter is claude:
        result["bundled"] = claude_desktop.bundled(Path(agent.executable))
    with tempfile.TemporaryDirectory(prefix="ai-bridge-probe-") as cwd:
        checks = [executable + ["--version"], executable + adapter.HELP]
        reason = None
        try:
            adapter.validate_customizations(agent, None)
        except (OSError, ValueError) as error:
            reason = str(error)
        if agent.provider == "codex" and reason is None:
            checks += [executable + ["exec", "resume", "--help"], executable + codex.LOGIN_STATUS]
        if adapter is claude and reason is None:
            checks.append(executable + claude.LOGIN_STATUS)
        (version_code, version_text), (help_code, help_text), *additional = await asyncio.gather(
            *(_probe(command, env, cwd) for command in checks))
    version = _VERSION.search(version_text) if version_code == 0 else None
    if version is None:
        return {**result, "reason": "The executable did not report a version"}

    result.update(available=True, version=version.group())
    if additional:
        result["authentication"] = adapter.authentication(*additional[-1])
    if reason:
        return {**result, "reason": reason}
    if help_code != 0 or not adapter.supports(version.groups(), help_text):
        return {**result, "reason": "This CLI version cannot enforce the required bridge options"}
    if adapter is claude and result["authentication"] != "authenticated":
        result["available"] = False
        return {**result, "reason": "Sign in to Claude Code via claude auth login and check claude auth status"}
    result["modes"] = list(adapter.MODES)
    if adapter is codex:
        resume_code, resume_help = additional[0]
        result["resume"] = resume_code == 0 and all(option in resume_help for option in codex.RESUME_FLAGS)
    else:
        result["resume"] = adapter.RESUME_FLAG in help_text
    return result


def parse_result(provider: str, stdout: str, stderr: str, code: int) -> dict:
    response, session_id, provider_error = _PROVIDERS[provider].parse(stdout.lstrip("\ufeff"))
    result = {"final_response": response,
              "session_id": session_id if session_id and _SESSION.fullmatch(session_id) else None,
              "error": None}
    if code == 0 and not provider_error and response:
        return result

    if provider == "claude":
        result.update(final_response=None, session_id=None)
    diagnostic = f"{provider_error or ''}\n{stderr}".lower()
    if re.search(r"\b429\b|rate[ _-]?limit|usage[ _-]?limit|hit your limit|credit balance is too low|resource_exhausted|quota|credits exhausted", diagnostic):
        kind, message = "rate_limited", "The provider reported a quota or rate limit"
    elif re.search(r"\b401\b|unauthenticated|invalid api key|please run /login|authentication.{0,20}required|not logged in|no credentials|"
                   r"(?:please |must )sign in|(?:please |must )log in|invalid_grant|token expired|"
                   r"select an auth method|oauth.*(?:failed|expired)|auth.*missing", diagnostic):
        kind, message = "authentication_required", "Sign in with this provider's CLI before retrying"
    elif code == 0 and not provider_error:
        kind, message = "invalid_response", "The provider returned no complete assistant response"
    elif re.search(r"permission denied|access (?:is )?denied|sandbox (?:failed|unavailable)", diagnostic):
        kind, message = "permission_denied", "Provider sandbox or filesystem access was denied"
    elif re.search(r"unknown (?:option|argument)|unrecognized (?:option|argument)|unsupported flag", diagnostic):
        kind, message = "unsupported_capability", "The installed CLI rejected a required option"
    else:
        kind, message = "provider_error", f"The provider command failed (exit {code})"
    result["error"] = {"kind": kind, "message": message}
    return result
