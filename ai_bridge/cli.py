"""Local setup and administration. Registration uses Codex's supported MCP CLI."""
import argparse
import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
import tomllib

from .profile_manager import add_agent, authenticate, config_root, find_executable, init_config, load_agents
from .security import redact
from .task_manager import Manager, bridge_command, ensure_worker, worker


def register():
    exe = find_executable("codex")
    if not exe:
        raise ValueError("Codex CLI executable was not found")
    home = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex"))
    config = home / "config.toml"
    def read():
        return tomllib.loads(config.read_text(encoding="utf-8-sig")) if config.exists() else {}
    name = "local-ai-bridge"
    command = bridge_command("serve")
    before = read()
    servers = before.get("mcp_servers", {})
    entry = {"command": command[0], "args": command[1:], "env": {"AI_BRIDGE_HOME": str(config_root())}}
    if name in servers:
        if not all(servers[name].get(k) == v for k, v in entry.items()) or servers[name].get("enabled") is False:
            raise ValueError("An incompatible MCP entry already uses local-ai-bridge. Existing entry preserved.")
    else:
        subprocess.run([exe, "mcp", "add", name, "--env", "AI_BRIDGE_HOME=" + str(config_root()), "--", *command],
                       check=True, stdout=subprocess.DEVNULL)
    after = read()
    registered = after.get("mcp_servers", {}).pop(name, {})
    if not all(registered.get(k) == v for k, v in entry.items()):
        raise RuntimeError("MCP registration could not be verified")
    if not after.get("mcp_servers"):
        after.pop("mcp_servers", None)
    before.get("mcp_servers", {}).pop(name, None)
    if not before.get("mcp_servers"):
        before.pop("mcp_servers", None)
    if before != after:
        raise RuntimeError("Other config values changed during registration. Review config.toml before continuing.")
    return {"registered": name, "preserved_other_servers": sorted(after.get("mcp_servers", {}))}


def main():
    p = argparse.ArgumentParser(prog="ai-bridge")
    sub = p.add_subparsers(dest="cmd", required=True)
    for name in ("init", "doctor", "agents", "serve", "worker", "register-mcp"):
        sub.add_parser(name)
    a = sub.add_parser("add-agent")
    a.add_argument("id")
    a.add_argument("provider", choices=["codex", "gemini", "antigravity"])
    a.add_argument("--executable")
    sub.add_parser("auth").add_argument("agent_id")
    a = sub.add_parser("run")
    a.add_argument("agent_id")
    a.add_argument("prompt")
    a.add_argument("--cwd", default=os.getcwd())
    a.add_argument("--name", default="CLI task")
    a.add_argument("--mode", choices=["read_only", "workspace_write"], default="read_only")
    a.add_argument("--timeout", type=int)
    a.add_argument("--context-file", action="append")
    a = sub.add_parser("history")
    for key in ("project", "agent-id", "status"):
        a.add_argument("--" + key)
    for name in ("status", "result", "cancel", "review"):
        sub.add_parser(name).add_argument("task_id")
    a = sub.add_parser("wait")
    a.add_argument("task_id")
    a.add_argument("--timeout", type=int, default=15)
    a = sub.add_parser("message")
    for key in ("agent_id", "session_id", "message"):
        a.add_argument(key)
    args = p.parse_args()

    async def run():
        if os.environ.get("AI_BRIDGE_WORKER_TASK"):
            raise PermissionError("Recursive bridge invocation is disabled")
        cmd = args.cmd
        if cmd == "init":
            return {"config": str(init_config())}
        if cmd == "add-agent":
            return {"agent_id": add_agent(args.id, args.provider, args.executable).id}
        if cmd == "auth":
            return authenticate(load_agents()[args.agent_id])
        if cmd == "worker":
            return await worker()
        if cmd == "serve":
            from .server import serve
            return await serve()
        m = Manager()
        if cmd == "register-mcp":
            return register()
        if m.store.pending() or m.store.listing(status="running", limit=1):
            await ensure_worker(m.root)
        if cmd in ("doctor", "agents"):
            return await m.list_agents()
        if cmd == "run":
            return await m.submit_task(args.agent_id, args.prompt, str(Path(args.cwd).resolve()), args.name,
                                       args.mode, timeout=args.timeout, context_files=args.context_file)
        if cmd == "history":
            return await m.list_tasks(args.agent_id, args.project, args.status)
        if cmd == "wait":
            return await m.wait_for_task(args.task_id, args.timeout)
        if cmd == "message":
            return await m.send_message(args.agent_id, args.session_id, args.message)
        method = {"status": m.get_task_status, "result": m.get_task_result,
                  "cancel": m.cancel_task, "review": m.review_changes}[cmd]
        return await method(args.task_id)
    try:
        value = asyncio.run(run())
        if isinstance(value, int):
            return value
        if value is not None:
            print(json.dumps(value, indent=2, ensure_ascii=True))
        return 0
    except (OSError, ValueError, KeyError, RuntimeError, subprocess.SubprocessError) as exc:
        print(redact(str(exc)), file=sys.stderr)
        return 1
