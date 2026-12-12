"""Local setup and administration. Registration uses Codex's supported MCP CLI."""
import argparse
import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
import tomllib
from datetime import datetime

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


async def quota_cards(*, overview=False):
    from .codex_quota import codex_quota
    from .quota import google_quota

    async def read(agent):
        name = {"codex": "Codex", "antigravity": "Google", "gemini": "Gemini CLI", "claude": "Claude Code"}[agent.provider]
        card = {"Name": agent.display_name, "Source": name + " · " + agent.id, "Note": "", "Lines": []}
        if not agent.enabled:
            return {**card, "Note": "此代理已停用"}
        try:
            if agent.provider == "claude":
                from .providers import inspect_agent
                from .catalog import claude_note
                return {**card, "Note": claude_note(await inspect_agent(agent))}
            rows = await (codex_quota(agent) if agent.provider == "codex" else google_quota(agent))
            notes = []
            for row in rows:
                if row["note"] and row["remaining"] is None and row["note"] not in notes:
                    notes.append(row["note"])
                if not row["label"] or (len(rows) == 1 and row["remaining"] is None and not row["reset"]):
                    continue
                reset = row["reset"]
                if reset:
                    try:
                        instant = datetime.fromisoformat(reset).astimezone()
                        reset = instant.strftime("%m/%d %H:%M") if instant.timestamp() > 0 else ""
                    except ValueError:
                        reset = reset[:16]
                label = row["label"].replace("Five Hour Limit Remaining", "5 小時").replace(
                    "Weekly Limit Remaining", "每週").replace("Gemini Models", "Gemini").replace(
                    "Claude and GPT models", "Claude 與 GPT")
                card["Lines"].append({"Label": label, "Remaining": row["remaining"], "Reset": reset})
            card["Note"] = " ".join(notes)
            if agent.provider == "antigravity":
                card["Lines"].sort(key=lambda item: (item["Label"].split(" · ")[0], "每週" in item["Label"]))
        except (OSError, ValueError, RuntimeError, TimeoutError):
            card["Note"] = "暫時無法查詢，請稍後再試。"
        return card

    agents = [a for a in load_agents().values()
              if not (overview and a.provider == "codex" and a.id == "codex-secondary")]
    return await asyncio.gather(*(read(agent) for agent in agents))


def main():
    p = argparse.ArgumentParser(prog="ai-bridge")
    sub = p.add_subparsers(dest="cmd", required=True)
    for name in ("init", "doctor", "agents", "serve", "worker", "register-mcp", "routing", "save-routing", "budget-status", "budget-wake", "budget-wake-rest", "budget-ack", "budget-allow"):
        sub.add_parser(name)
    sub.add_parser("quota").add_argument("--overview", action="store_true", help="Show profiles included in the Roster quota overview")
    a = sub.add_parser("add-agent")
    a.add_argument("id")
    a.add_argument("provider", choices=["claude", "codex", "gemini", "antigravity"])
    a.add_argument("--executable")
    a = sub.add_parser("auth")
    a.add_argument("agent_id")
    a.add_argument("--provider", help="Only sign in if the configured provider matches")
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
        if cmd in ("budget-status", "budget-wake", "budget-wake-rest"):
            from .routing import budget_status
            return await budget_status(wake=cmd != "budget-status", rested=cmd == "budget-wake-rest")
        if cmd in ("budget-ack", "budget-allow"):
            from .routing import budget_action
            return budget_action(cmd, json.loads(sys.stdin.buffer.read(4096)))
        if cmd in ("routing", "save-routing"):
            from .routing import page
            return await page(sys.stdin.buffer.read(65537) if cmd == "save-routing" else None)
        if cmd == "quota":
            return await quota_cards(overview=args.overview)
        if cmd == "add-agent":
            return {"agent_id": add_agent(args.id, args.provider, args.executable).id}
        if cmd == "auth":
            agent = load_agents()[args.agent_id]
            if args.provider and agent.provider != args.provider:
                raise ValueError("The requested login provider changed")
            return authenticate(agent)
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
