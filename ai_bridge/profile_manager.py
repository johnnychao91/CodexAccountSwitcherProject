"""Private, explicit profiles for subscription-backed command-line agents."""
from __future__ import annotations

from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import re
import subprocess
import tomllib
from functools import lru_cache
import time

from . import claude_desktop

REPO = Path(__file__).resolve().parent.parent
ID = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}$")


@dataclass(frozen=True)
class Agent:
    id: str
    display_name: str
    provider: str
    executable: str | None = None
    profile_directory: Path | None = None
    model: str | None = None
    enabled: bool = True
    max_concurrent: int = 1
    timeout: int = 600
    modes: tuple[str, ...] = ("read_only",)
    provider_options: dict = field(default_factory=dict)


def _overlap(a: Path, b: Path) -> bool:
    a, b = a.resolve(), b.resolve()
    return a == b or a in b.parents or b in a.parents


def config_root() -> Path:
    default = Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local" / "share") / "AI Bridge"
    root = Path(os.environ.get("AI_BRIDGE_HOME", str(default))).expanduser().resolve()
    protected = [REPO, Path.home() / ".codex", Path.home() / ".gemini", Path.home() / ".claude"]
    if os.environ.get("CODEX_HOME"):
        protected.append(Path(os.environ["CODEX_HOME"]).expanduser())
    if any(_overlap(root, p) for p in protected) or any((p / ".git").exists() for p in (root, *root.parents)):
        raise ValueError("AI Bridge configuration must be outside the repository")
    return root


def _mkdir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    if os.name != "nt":
        path.chmod(0o700)


def _write_new(path: Path, contents: str) -> None:
    try:
        with path.open("x", encoding="utf-8", newline="\n") as stream:
            if os.name != "nt":
                os.fchmod(stream.fileno(), 0o600)
            stream.write(contents)
    except FileExistsError:
        pass


def init_config() -> Path:
    root = config_root()
    _mkdir(root)
    _mkdir(root / "profiles")
    example = Path(__file__).parent / "agents.example.toml"
    _write_new(root / "agents.toml", example.read_text(encoding="utf-8"))
    return root / "agents.toml"


def worktree_root() -> Path:
    root = config_root()
    with (root / "agents.toml").open("rb") as stream:
        raw = tomllib.load(stream).get("bridge", {}).get("worktree_root")
    if raw is None:
        # The Windows restricted token cannot traverse owner-only credential storage.
        raw = str(root.with_name(root.name + " Worktrees"))
    if not isinstance(raw, str) or not Path(raw).expanduser().is_absolute():
        raise ValueError("worktree_root must be an absolute directory")
    directory = Path(raw).expanduser().resolve()
    if (any(_overlap(directory, p) for p in (root, REPO, Path.home() / ".codex", Path.home() / ".gemini", Path.home() / ".claude",
                                             Path(os.environ.get("CODEX_HOME", Path.home() / ".codex"))))
            or any((p / ".git").exists() for p in (directory, *directory.parents))):
        raise ValueError("Choose a separate worktree root outside repositories and private state")
    return directory


def native_tool(name: str) -> str | None:
    """Search absolute PATH entries without Windows' implicit cwd lookup."""
    names = [name + ".exe"] if os.name == "nt" and not Path(name).suffix else [name]
    for entry in os.get_exec_path():
        directory = Path(entry.strip('"'))
        if not directory.is_absolute() or directory.resolve() == Path.cwd().resolve():
            continue
        for filename in names:
            candidate = directory / filename
            if candidate.is_file() and os.access(candidate, os.X_OK):
                return str(candidate.resolve())
    return None


def _resolve_executable(provider: str, explicit: str | None = None) -> str | None:
    name = {"codex": "codex", "gemini": "gemini", "antigravity": "agy", "claude": "claude"}.get(provider)
    if not name:
        raise ValueError(f"Unsupported provider: {provider}")
    candidates: list[Path] = []
    if explicit:
        path = Path(explicit).expanduser()
        if path.is_absolute():
            candidates.append(path)
        elif path.name == explicit and (resolved := native_tool(explicit)):
            candidates.append(Path(resolved))
    else:
        if provider == "codex":
            local = os.environ.get("LOCALAPPDATA")
            if local:
                candidates.extend(sorted(Path(local).glob("Microsoft/WindowsApps/OpenAI.Codex_*/app/resources/codex.exe"), reverse=True))
            program_files = os.environ.get("ProgramFiles")
            if program_files:
                candidates.extend(sorted((Path(program_files) / "WindowsApps").glob("OpenAI.Codex_*/app/resources/codex.exe"), reverse=True))
            candidates.extend(sorted((Path.home() / ".codex" / "bin").glob("**/codex.exe"), reverse=True))
            if os.name == "nt" and not any(p.is_file() for p in candidates):
                try:
                    ps = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
                    process = subprocess.run([ps, "-NoProfile", "-NonInteractive", "-Command", "Get-Process Codex -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Path -Unique"], capture_output=True, text=True, timeout=5, check=False)
                    candidates.extend(Path(p.strip()) for p in process.stdout.splitlines()
                                      if Path(p.strip()).parent.name.lower() == "resources")
                except (OSError, subprocess.TimeoutExpired):
                    pass
        if provider == "claude":
            candidates.append(Path.home() / ".local" / "bin" / ("claude.exe" if os.name == "nt" else "claude"))
            if os.name == "nt" and os.environ.get("LOCALAPPDATA"):
                candidates.append(Path(os.environ["LOCALAPPDATA"]) / "Microsoft/WinGet/Links/claude.exe")
        found = native_tool(name)
        if found:
            candidates.append(Path(found))
        if provider == "gemini" and os.environ.get("APPDATA"):
            candidates.append(Path(os.environ["APPDATA"]) / "npm/node_modules/@google/gemini-cli/dist/index.js")
    for path in candidates:
        ext = path.suffix.lower()
        allowed = os.name != "nt" or ext == ".exe" or (provider == "gemini" and ext in {".js", ".mjs"})
        if allowed and path.is_file() and ext not in {".cmd", ".bat", ".ps1"}:
            resolved = path.resolve()
            if provider == "claude" and claude_desktop.bundled(resolved) and not claude_desktop.trusted(resolved):
                continue
            return str(resolved)
    if provider == "claude" and not explicit:
        return claude_desktop.discover()
    return None


def find_executable(provider: str, explicit: str | None = None) -> str | None:
    if explicit:
        return _resolve_executable(provider, explicit)
    result = _find_default(provider, int(time.monotonic() // 30), os.environ.get("PATH"), str(Path.home()),
                           os.environ.get("LOCALAPPDATA"), os.environ.get("APPDATA"))
    if provider == "claude" and result and claude_desktop.bundled(Path(result)) and not claude_desktop.trusted(Path(result)):
        return claude_desktop.discover()
    return result


@lru_cache(maxsize=32)
def _find_default(provider, window, path, home, local, roaming):
    try:
        return _resolve_executable(provider)
    except OSError:
        if provider != "claude":
            raise
        # Optional installations may point to an inaccessible WinGet link.
        return None


def _profile(id: str, raw: str | None = None) -> Path:
    root = config_root()
    base = (root / "profiles").resolve()
    if base.parent != root:
        raise ValueError("Linked profiles directory is outside private storage")
    path = Path(raw).expanduser().resolve() if raw else (base / id).resolve()
    if path == base or base not in path.parents:
        raise ValueError(f"Profile for {id} must be inside the private profiles directory")
    protected_paths = [Path.home() / ".codex", Path.home() / ".gemini", Path.home() / ".claude", REPO]
    if os.environ.get("CODEX_HOME"):
        protected_paths.append(Path(os.environ["CODEX_HOME"]).expanduser())
    for protected in protected_paths:
        if _overlap(path, protected):
            raise ValueError(f"Profile for {id} overlaps protected storage")
    return path


def load_agents() -> dict[str, Agent]:
    path = config_root() / "agents.toml"
    with path.open("rb") as stream:
        data = tomllib.load(stream)
    result: dict[str, Agent] = {}
    for item in data.get("agents", []):
        ident = item.get("id", "")
        if not isinstance(ident, str) or not ID.fullmatch(ident) or ident in result:
            raise ValueError(f"Invalid or duplicate agent id: {ident!r}")
        provider = item.get("provider", "")
        raw_profile = item.get("profile_directory")
        if raw_profile is not None and not isinstance(raw_profile, str):
            raise ValueError(f"Invalid profile_directory for {ident}")
        profile = _profile(ident, raw_profile) if provider == "codex" or raw_profile else None
        if profile and any(a.profile_directory and _overlap(profile, a.profile_directory) for a in result.values()):
            raise ValueError(f"Overlapping profile: {ident}")
        maximum, timeout = item.get("max_concurrent", 1), item.get("timeout", 600)
        if type(maximum) is not int or maximum < 1 or type(timeout) is not int or timeout < 1:
            raise ValueError(f"Invalid limits for {ident}")
        modes = item.get("modes", ["read_only"])
        if not isinstance(modes, list) or not modes or any(x not in ("read_only", "workspace_write") for x in modes):
            raise ValueError(f"Invalid modes for {ident}")
        options = item.get("provider_options", {})
        if not isinstance(options, dict):
            raise ValueError(f"Invalid provider_options for {ident}")
        if (not isinstance(item.get("display_name", ident), str)
                or type(item.get("enabled", True)) is not bool
                or (item.get("model") is not None and not isinstance(item["model"], str))
                or (item.get("executable") is not None and not isinstance(item["executable"], str))
                or (raw_profile is not None and not isinstance(raw_profile, str))):
            raise ValueError(f"Invalid agent fields for {ident}")
        result[ident] = Agent(ident, item.get("display_name", ident), provider,
                              find_executable(provider, item.get("executable")), profile,
                              item.get("model"), item.get("enabled", True), maximum, timeout,
                              tuple(modes), options)
    return result


def _prepare(agent: Agent) -> Path:
    if not agent.profile_directory:
        raise ValueError("Agent has no isolated profile")
    profile = _profile(agent.id, str(agent.profile_directory))
    # Recheck configured peers when executing, not just during initial loading.
    agents_file = config_root() / "agents.toml"
    if agents_file.exists():
        peers = load_agents()
        if agent.id in peers and peers[agent.id].profile_directory != profile:
            raise ValueError("Agent profile changed")
        if any(a.id != agent.id and a.profile_directory and _overlap(profile, a.profile_directory) for a in peers.values()):
            raise ValueError("Agent profile overlaps another profile")
    _mkdir(profile)
    if agent.provider == "codex":
        conf = profile / "config.toml"
        for sensitive in (conf, profile / "auth.json"):
            if sensitive.is_symlink() or (sensitive.exists() and sensitive.stat().st_nlink > 1):
                raise ValueError("Linked Codex configuration or credentials are not allowed")
        _write_new(conf, 'cli_auth_credentials_store = "file"\n')
        with conf.open("rb") as stream:
            if tomllib.load(stream).get("cli_auth_credentials_store") != "file":
                raise ValueError("Codex profile must use file-only credential storage")
    return profile


def agent_env(agent: Agent) -> dict[str, str]:
    profile = _prepare(agent) if agent.profile_directory else None
    if agent.provider == "codex" and profile is None:
        raise ValueError("Codex requires an isolated profile")
    allowed = {"PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "COMSPEC", "TEMP", "TMP", "LANG", "TERM", "NO_COLOR"}
    env = {k: v for k, v in os.environ.items() if k.upper() in allowed}
    env["AI_BRIDGE_WORKER_TASK"] = "1"
    if profile is None:
        env.update({k: v for k, v in os.environ.items() if k.upper() in {"HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA"}})
    else:
        env.update({"HOME": str(profile), "USERPROFILE": str(profile),
                    "APPDATA": str(profile / "AppData" / "Roaming"),
                    "LOCALAPPDATA": str(profile / "AppData" / "Local")})
        for key, folder in (("XDG_CACHE_HOME", "cache"), ("XDG_CONFIG_HOME", "config"),
                            ("XDG_STATE_HOME", "state"), ("XDG_DATA_HOME", "data"), ("TEMP", "tmp")):
            private = profile / folder
            if private.resolve().parent != profile:
                raise ValueError("Linked profile storage is outside the isolated home")
            _mkdir(private)
            env[key] = str(private)
        env["TMP"] = env["TMPDIR"] = env["TEMP"]
    if agent.provider == "codex":
        env["CODEX_HOME"] = str(profile)
    elif agent.provider == "gemini" and profile is not None:
        env["GEMINI_CLI_HOME"] = str(profile)
    elif agent.provider == "claude":
        if profile:
            env["CLAUDE_CONFIG_DIR"] = str(profile / ".claude")
        env["CLAUDE_CODE_DISABLE_AUTO_MEMORY"] = "1"
        env["DISABLE_AUTOUPDATER"] = "1"
    elif agent.provider not in {"antigravity", "gemini"}:
        raise ValueError(f"Unsupported provider: {agent.provider}")
    return env


def authenticate(agent: Agent) -> int:
    if not agent.executable:
        raise FileNotFoundError(f"Executable not found for {agent.id}")
    env = agent_env(agent)
    if agent.provider == "codex":
        command = [agent.executable, "login"]
    elif agent.provider == "gemini":
        command = [agent.executable]
        if Path(agent.executable).suffix.lower() in {".js", ".mjs"}:
            node = native_tool("node")
            if not node:
                raise FileNotFoundError("Node.js is required to run Gemini CLI")
            command.insert(0, node)
    elif agent.provider == "claude":
        if claude_desktop.bundled(Path(agent.executable)) and not claude_desktop.trusted(Path(agent.executable)):
            raise ValueError("Unverified Claude Desktop CLI")
        command = [agent.executable, "auth", "login"]
    elif agent.provider == "antigravity":
        command = [agent.executable]
    else:
        raise ValueError("Interactive login is not supported for this provider")
    login_cwd = config_root() / "login"
    _mkdir(login_cwd)
    return subprocess.run(command, env=env, cwd=login_cwd, check=False).returncode


def add_agent(id: str, provider: str, executable: str | None = None) -> Agent:
    if not ID.fullmatch(id):
        raise ValueError("Invalid agent id")
    path = init_config()
    if id in load_agents():
        raise ValueError("Agent already exists")
    _resolve_executable(provider, executable)
    display = "Claude Code" if provider == "claude" and id == "claude" else id
    lines = ["", "[[agents]]", f"id = {json.dumps(id)}", f"display_name = {json.dumps(display)}",
             f"provider = {json.dumps(provider)}", "enabled = true", "max_concurrent = 1",
             "timeout = 600", 'modes = ["read_only"]']
    if executable:
        lines.append(f"executable = {json.dumps(executable)}")
    with path.open("a", encoding="utf-8", newline="\n") as stream:
        stream.write("\n".join(lines) + "\n")
    return load_agents()[id]
