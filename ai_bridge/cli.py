"""Local setup and administration."""
import argparse
import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
from datetime import datetime

from .profile_manager import add_agent, authenticate, init_config, load_agents
from .security import redact
from .task_manager import Manager, ensure_worker, worker


async def quota_cards(*, overview=False):
    from .codex_quota import codex_quota
    from .quota import google_quota, quota_token
    from .roles import profile_id

    async def read(agent):
        name = {"codex": "Codex", "antigravity": "Google", "gemini": "Gemini CLI", "claude": "Claude Code"}[agent.provider]
        card = {"Name": agent.display_name, "Source": name + " · " + agent.id, "Note": "", "Lines": []}
        if overview:
            card.update(Agent=agent.id, Provider=agent.provider, Disabled=not agent.enabled,
                        Profile=quota_token(getattr(agent, "profile_directory", None) or "default"),
                        CanLogin=bool(agent.enabled and getattr(agent, "executable", None)
                                      and agent.provider in ("claude", "antigravity")))
        if not agent.enabled:
            return {**card, "Note": "此代理已停用"}
        try:
            if agent.provider == "claude":
                from .providers import inspect_agent
                from .catalog import claude_note
                probe = await inspect_agent(agent)
                if overview:
                    card.update(Uncertain=probe.get("authentication") not in ("required", "authenticated"),
                                SignedOut=probe.get("authentication") == "required",
                                CanLogin=bool(card["CanLogin"] and probe.get("version")))
                return {**card, "Note": claude_note(probe)}
            codex = agent.provider == "codex"
            home = getattr(agent, "profile_directory", None)
            owner = profile_id(home) if codex and overview else "agent:" + agent.id
            rows = await (codex_quota(agent) if agent.provider == "codex" else google_quota(agent, overview=overview))
            if codex and overview and any(row.get("window") for row in rows) and (not owner or owner != profile_id(home)):
                return {**card, "Note": "無法確認帳號，請重新整理。"}
            if overview:
                card["Identity"] = owner if codex else next((r["identity"] for r in rows if r.get("identity")), "")
                card["SignedOut"] = any(r.get("signed_out") for r in rows)
            notes = []
            for row in rows:
                if row["note"] and row["remaining"] is None and row["note"] not in notes:
                    notes.append(row["note"])
                if not row["label"] or (len(rows) == 1 and row["remaining"] is None and not row["reset"] and not row.get("pool")):
                    continue
                reset = row["reset"]
                reported = None
                if reset:
                    try:
                        instant = datetime.fromisoformat(reset).astimezone()
                        reported = instant.isoformat() if instant.timestamp() > 0 else None
                        reset = instant.strftime("%m/%d %H:%M") if instant.timestamp() > 0 else ""
                    except ValueError:
                        reset = reset[:16]
                label = row["label"].replace("Five Hour Limit Remaining", "5 小時").replace(
                    "Weekly Limit Remaining", "每週").replace("Gemini Models", "Gemini").replace(
                    "Claude and GPT models", "Claude 與 GPT")
                line = {"Label": label, "Remaining": row["remaining"], "Reset": reset}
                if overview:
                    line.update(Disabled=bool(row.get("disabled")), ReportedReset=reported, Owner=owner, Agent=agent.id,
                                Pool=row.get("pool"), Window=row.get("window"))
                card["Lines"].append(line)
            card["Note"] = " ".join(notes)
            if agent.provider == "antigravity":
                if overview and card["Lines"]:
                    card["Note"] = "已取得 CLI 用量。" + card["Note"]
                card["Lines"].sort(key=lambda item: (item["Label"].split(" · ")[0], "每週" in item["Label"]))
        except (OSError, ValueError, RuntimeError, TimeoutError, KeyError, TypeError, OverflowError):
            if overview:
                card["Uncertain"] = True
                if agent.provider == "claude":
                    card["CanLogin"] = False
            card["Note"] = "暫時無法查詢，請稍後再試。"
        return card

    configured = load_agents()
    agents = [a for a in configured.values()
              if not (overview and a.provider == "codex" and not getattr(a, "profile_directory", None))]
    cards = await asyncio.gather(*(read(agent) for agent in agents))
    if overview:
        for provider, title in (("antigravity", "Antigravity"), ("claude", "Claude Code")):
            if provider not in configured and not any(a.provider == provider for a in agents):
                cards.append(dict(Name=title, Source="AI Bridge", Provider=provider, Agent=provider,
                                  Note="尚未加入代理。", CanAdd=True, Lines=[]))
        # Distinguish removed agents from an incomplete transport result.
        for card in cards:
            card["SnapshotSize"] = len(cards)
    return cards


def main():
    p = argparse.ArgumentParser(prog="ai-bridge")
    sub = p.add_subparsers(dest="cmd", required=True)
    for name in ("setup", "init", "doctor", "agents", "serve", "worker", "register-mcp", "routing", "save-routing", "quota-resets", "quota-reset", "budget-status", "budget-wake", "budget-wake-rest", "budget-ack", "budget-allow", "budget-reset"):
        sub.add_parser(name)
    sub.add_parser("quota").add_argument("--overview", action="store_true", help="Show profiles included in the Roster quota overview")
    for name in ("export-routing", "import-routing"):
        sub.add_parser(name).add_argument("path", type=Path)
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
        if cmd in ("quota-resets", "quota-reset"):
            from .routing import quota_resets
            return quota_resets() if cmd == "quota-resets" else quota_resets(json.loads(sys.stdin.buffer.read(4096)))
        if cmd in ("budget-status", "budget-wake", "budget-wake-rest"):
            from .routing import budget_status
            return await budget_status(wake=cmd != "budget-status", rested=cmd == "budget-wake-rest")
        if cmd in ("budget-ack", "budget-allow", "budget-reset"):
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
            if args.provider and (agent.provider != args.provider or not agent.enabled):
                raise ValueError("The requested login provider changed")
            return authenticate(agent)
        if cmd == "worker":
            return await worker()
        if cmd == "serve":
            from .server import serve
            return await serve()
        if cmd == "setup":
            from .setup import interactive
            return interactive()
        if cmd == "register-mcp":
            from .registration import register
            return register()
        if cmd in ("export-routing", "import-routing"):
            from .portable import export_preferences, import_preferences
            return (export_preferences if cmd == "export-routing" else import_preferences)(args.path)
        m = Manager()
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
