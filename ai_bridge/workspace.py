"""Prepare isolated Git worktrees and collect reviewable changes."""
import os
import difflib
from pathlib import Path
import re
import shutil
import subprocess

from .security import private_file
from .profile_manager import native_tool

_MAX_DIFF = 1024 * 1024


def _name_status(output):
    if not output:
        return []
    fields = output.split("\0")
    if fields[-1] or len(fields) % 2 != 1:
        raise RuntimeError("Incomplete Git name-status output")
    return list(zip(fields[0:-1:2], fields[1:-1:2]))


def _git(cwd, *args, check=True):
    executable = native_tool("git")
    if not executable and os.name == "nt" and os.environ.get("ProgramFiles"):
        candidate = Path(os.environ["ProgramFiles"]) / "Git" / "cmd" / "git.exe"
        executable = str(candidate) if candidate.exists() else None
    if not executable:
        raise RuntimeError("Git executable not found")
    env = os.environ.copy()
    env.update({"GIT_TERMINAL_PROMPT": "0", "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_OPTIONAL_LOCKS": "0"})
    for key in list(env):
        if key.startswith("GIT_") and key not in ("GIT_CONFIG_NOSYSTEM", "GIT_CONFIG_GLOBAL", "GIT_TERMINAL_PROMPT", "GIT_OPTIONAL_LOCKS"):
            del env[key]
    result = subprocess.Popen([executable, "-c", "core.hooksPath=" + os.devnull, "-c", "core.fsmonitor=false", "-c", "core.quotepath=false", *args], cwd=str(cwd), env=env, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    data = result.stdout.read(_MAX_DIFF + 1)
    oversized = len(data) > _MAX_DIFF
    if oversized:
        result.kill()
    result.stdout.close()
    result.wait()
    if oversized and (args[0] != "diff" or "--name-status" in args):
        raise RuntimeError("Git output exceeded the limit")
    if check and result.returncode and not oversized:
        raise RuntimeError("Git command failed: " + args[0])
    return data[:_MAX_DIFF].decode("utf-8", "replace")


def prepare(project: Path, mode: str, agent_id: str, task_id: str, worktree_root: Path) -> dict:
    if mode not in ("read_only", "workspace_write"):
        raise ValueError("Unsupported workspace mode")
    project = Path(project).resolve(strict=True)
    if not project.is_dir():
        raise ValueError("Project must be a directory")
    if mode == "read_only":
        return {"cwd": str(project), "project": str(project), "base_commit": None, "branch": None, "dirty_base": False, "mode": mode}
    root = Path(_git(project, "rev-parse", "--show-toplevel").strip()).resolve()
    relative = project.relative_to(root)
    filters = _git(root, "config", "--local", "--includes", "--get-regexp", r"^filter\..*\.(clean|smudge|process)$", check=False)
    if filters.strip():
        raise RuntimeError("Configured Git checkout filters are not supported")
    base = _git(root, "rev-parse", "HEAD").strip()
    dirty = bool(_git(root, "status", "--porcelain=v1", "--untracked-files=normal").strip())
    branch = _git(root, "branch", "--show-current").strip()
    result = {"cwd": str(project), "project": str(root), "base_commit": base, "branch": branch, "dirty_base": dirty, "mode": mode}
    if mode == "workspace_write":
        # No configured checkout filters may execute during worktree creation.
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", agent_id) or not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", task_id):
            raise ValueError("Invalid agent or task identifier")
        worktree_root = Path(worktree_root).resolve()
        if worktree_root.is_relative_to(root):
            raise ValueError("Worktree root must be outside the project")
        worktree_root.mkdir(parents=True, exist_ok=True)
        path = worktree_root / (agent_id + "-" + task_id)
        branch = "ai/" + agent_id + "/" + task_id
        if path.exists():
            raise FileExistsError(str(path))
        _git(root, "worktree", "add", "-b", branch, "--", str(path), base)
        cwd = (path / relative).resolve()
        if not cwd.is_relative_to(path) or not cwd.is_dir():
            raise ValueError(f"Subdirectory unavailable inside retained worktree {path}")
        result.update({"cwd": str(cwd), "worktree": str(path), "branch": branch})
    return result


def review(workspace: dict) -> dict:
    if workspace.get("mode") == "read_only":
        return {"modified_files": [], "added_files": [], "deleted_files": [], "diff": "", "staged_files": [], "staged_diff": "", "commits": [], "summary": "Read-only workspace; changes are not attributed to this task"}
    root = Path(workspace.get("worktree", workspace["project"]))
    filters = _git(root, "config", "--local", "--includes", "--get-regexp", r"^filter\..*\.(clean|smudge|process)$", check=False)
    if filters.strip():
        raise RuntimeError("Configured Git filters are not supported")
    base = workspace["base_commit"]
    names = {"modified_files": set(), "added_files": set(), "deleted_files": set()}
    # Compare the final working tree against the recorded base, including commits.
    status = _git(root, "diff", "--no-ext-diff", "--no-textconv", "--name-status", "-z", "--no-renames", base, "--")
    for kind, name in _name_status(status):
        target = {"A": "added_files", "D": "deleted_files"}.get(kind[:1], "modified_files")
        names[target].add(name)
    staged_status = _git(root, "diff", "--cached", "--no-ext-diff", "--no-textconv", "--name-status", "-z", "--no-renames", "HEAD", "--")
    staged_files = [name for _, name in _name_status(staged_status)]
    untracked = _git(root, "ls-files", "--others", "--exclude-standard", "-z").split("\0")
    names["added_files"].update(name for name in untracked if name)
    def safe_name(name):
        parts = Path(name).parts
        sensitive = re.compile(r"(^\.env(?:\.|$)|credential|secret|password|token|(^|\.)((pem|key|p12|pfx))$|^\.ssh$|^\.aws$)", re.I)
        candidate = root / name
        return bool(parts) and not private_file(Path(name)) and not any(sensitive.search(part) for part in parts) and candidate.resolve().is_relative_to(root.resolve()) and not any((root.joinpath(*parts[:i])).is_symlink() for i in range(1, len(parts) + 1))
    withheld = sorted({name for name in [*(name for values in names.values() for name in values), *staged_files] if not safe_name(name)})
    safe_tracked = [name for values in names.values() for name in values if name not in untracked and safe_name(name)]
    # Small batches stay below Windows CreateProcess command-line limits.
    diff = ""
    for at in range(0, len(safe_tracked), 12):
        batch = safe_tracked[at:at + 12]
        diff += _git(root, "diff", "--no-ext-diff", "--no-textconv", "--no-renames", base, "--", *(":(literal)" + name for name in batch))
        if len(diff) >= _MAX_DIFF:
            diff = diff[:_MAX_DIFF]
            break
    staged_diff = ""
    safe_staged = [name for name in staged_files if safe_name(name)]
    for at in range(0, len(safe_staged), 12):
        batch = safe_staged[at:at + 12]
        staged_diff += _git(root, "diff", "--cached", "--no-ext-diff", "--no-textconv", "--no-renames", "HEAD", "--", *((":(literal)" + name) for name in batch))
        if len(staged_diff) >= _MAX_DIFF:
            staged_diff = staged_diff[:_MAX_DIFF]
            break
    for name in sorted(names["added_files"].intersection(untracked)):
        path = root / name
        if not safe_name(name) or not path.is_file() or len(diff) >= _MAX_DIFF:
            continue
        with path.open("rb") as stream:
            content = stream.read(_MAX_DIFF - len(diff))
        if b"\0" in content:
            diff += f"\nBinary untracked file: {name}\n"
        else:
            lines = content.decode("utf-8", "replace").splitlines(keepends=True)
            diff += "".join(difflib.unified_diff([], lines, fromfile="/dev/null", tofile="b/" + name))
        diff = diff[:_MAX_DIFF]
    commits = _git(root, "log", "--format=%h %s", base + "..HEAD", "--").splitlines()
    result = {key: sorted(value) for key, value in names.items()}
    result.update({"diff": diff, "staged_files": sorted(staged_files), "staged_diff": staged_diff,
                   "staged_diff_at_limit": len(staged_diff) >= _MAX_DIFF,
                   "withheld_content": withheld, "diff_at_limit": len(diff) >= _MAX_DIFF,
                   "commits": commits, "summary": f"{len(names['modified_files'])} modified, {len(names['added_files'])} added, {len(names['deleted_files'])} deleted, {len(staged_files)} staged"})
    return result
