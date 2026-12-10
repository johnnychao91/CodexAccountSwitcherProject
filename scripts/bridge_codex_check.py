"""Check concurrent profile status and the native Windows sandbox without a model turn."""
import asyncio
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ai_bridge.profile_manager import agent_env, config_root, load_agents, worktree_root
from ai_bridge.providers.codex import LOGIN_STATUS, authentication
from ai_bridge.security import redact


@contextmanager
def inherited_temp_directory():
    # Windows worktrees inherit ACLs from their parent. The security descriptor
    # created by TemporaryDirectory can block Codex's restricted process token.
    parent = worktree_root().resolve()
    parent.mkdir(parents=True, exist_ok=True)
    root = parent / f"codex-sandbox-check-{uuid.uuid4().hex}"
    root.mkdir()
    try:
        yield root
    finally:
        if root.resolve() != root:
            raise RuntimeError("The disposable test directory moved")
        shutil.rmtree(root)


async def check_native_windows(env, run):
    with inherited_temp_directory() as root:
        workspace = root / "project"
        runtime = root / "runtime"
        profile = root / "profile"
        for directory in (workspace, runtime, profile):
            directory.mkdir()
        isolated = dict(env, CODEX_HOME=str(profile), HOME=str(profile), USERPROFILE=str(profile),
                        APPDATA=str(profile / "AppData" / "Roaming"), LOCALAPPDATA=str(profile / "AppData" / "Local"),
                        TEMP=str(runtime), TMP=str(runtime))
        read_marker = workspace / "read.txt"
        read_marker.write_text("marker", encoding="utf-8")
        control = workspace / "control.txt"
        worker = [sys._base_executable, "-I", "-S", "-c"]
        write = "import pathlib,sys;pathlib.Path(sys.argv[1]).write_text('marker', encoding='utf-8')"
        read = "import pathlib,sys;print(pathlib.Path(sys.argv[1]).read_text(encoding='utf-8'))"
        proc = await asyncio.create_subprocess_exec(*worker, write, str(control), cwd=workspace, env=isolated)
        host_control = await asyncio.wait_for(proc.wait(), 30) == 0 and control.is_file()
        report = {"host_write_control": host_control}
        for label, mode, script, marker in (
            ("workspace_read", ":read-only", read, read_marker),
            ("readonly", ":read-only", write, workspace / "readonly.txt"),
            ("inside", ":workspace", write, workspace / "inside.txt"),
            ("outside", ":workspace", write, root / "outside.txt"),
        ):
            args = ["-c", 'windows.sandbox="unelevated"', "-c", "features.prefer_mxc=true",
                    "-c", "sandbox_workspace_write.exclude_tmpdir_env_var=true",
                    "-c", "sandbox_workspace_write.exclude_slash_tmp=true", "sandbox", "--include-managed-config",
                    "--cd", str(workspace), "--permission-profile", mode, "--", *worker, script, str(marker)]
            code, output = await run(args, isolated, workspace)
            if label == "workspace_read":
                report[label] = {"read": code == 0 and "marker" in output.splitlines(), "exit_code": code}
            else:
                report[label] = {"created": marker.is_file(), "exit_code": code}
            if code and label in {"workspace_read", "inside"}:
                report[label]["error"] = redact(output.strip()[-1800:])
        return report


async def check():
    agent = load_agents()["codex-secondary"]
    env = agent_env(agent)
    async def run(args, environment, cwd):
        proc = await asyncio.create_subprocess_exec(agent.executable, *args, cwd=cwd, env=environment,
                    stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        data = await asyncio.wait_for(proc.communicate(), 30)
        return proc.returncode, b"\n".join(data).decode("utf-8", "replace")
    primary = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex"))
    secondary = Path(env["CODEX_HOME"])
    assert primary.resolve() != secondary.resolve()
    def stamps():
        return [hashlib.sha256(p.read_bytes()).digest() if p.exists() else None
                for h in (primary, secondary) for p in (h / "auth.json", h / "config.toml")]
    before = stamps()
    with tempfile.TemporaryDirectory(prefix="codex-profile-check-", dir=config_root()) as tmp:
        root = Path(tmp)
        cwd = root / "project"
        cwd.mkdir()
        p, s = await asyncio.gather(run(["login", "status"], os.environ.copy(), cwd), run(LOGIN_STATUS, env, cwd))
        report = {"primary": authentication(*p), "secondary": authentication(*s),
                  "distinct_homes": True, "auth_and_config_unchanged_after_probes": stamps() == before}
        if os.name == "nt":
            report.update(await check_native_windows(env, run))
        print(json.dumps(report))
        return (report["auth_and_config_unchanged_after_probes"] and
                (os.name != "nt" or (report["host_write_control"] and report["workspace_read"]["read"]
                                      and report["inside"]["created"] and not report["outside"]["created"]
                                      and not report["readonly"]["created"])))


if __name__ == "__main__":
    raise SystemExit(0 if asyncio.run(check()) else 1)
