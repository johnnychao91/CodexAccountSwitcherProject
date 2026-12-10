"""Exercise the registered stdio command with a disposable read-only project."""
import argparse
import asyncio
import json
import os
from pathlib import Path
import tempfile
import tomllib
from uuid import uuid4


async def check(agents, check_denial=False):
    home = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex"))
    config = tomllib.loads((home / "config.toml").read_text(encoding="utf-8-sig"))
    entry = config["mcp_servers"]["local-ai-bridge"]
    proc = await asyncio.create_subprocess_exec(entry["command"], *entry["args"],
        env={**os.environ, **entry.get("env", {})}, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE)
    seq = 0
    async def rpc(method, params):
        nonlocal seq
        seq += 1
        proc.stdin.write(json.dumps(dict(jsonrpc="2.0", id=seq, method=method, params=params)).encode() + b"\n")
        await proc.stdin.drain()
        reply = json.loads(await asyncio.wait_for(proc.stdout.readline(), 80))
        if reply.get("id") != seq or "error" in reply:
            raise RuntimeError("Unexpected MCP response")
        return reply["result"]
    async def call(name, **args):
        reply = await rpc("tools/call", {"name": name, "arguments": args})
        if reply.get("isError"):
            raise ValueError(reply["content"][0]["text"])
        return json.loads(reply["content"][0]["text"])
    try:
        await rpc("initialize", {"protocolVersion": "2025-11-25", "capabilities": {},
                                 "clientInfo": {"name": "bridge-smoke", "version": "1"}})
        proc.stdin.write(b'{"jsonrpc":"2.0","method":"notifications/initialized"}\n')
        print("MCP tools", [t["name"] for t in (await rpc("tools/list", {}))["tools"]], flush=True)
        inventory = await call("list_agents")
        for a in inventory:
            print(a["agent_id"], a["version"], a["authentication"], a["modes"], a.get("reason", ""), flush=True)
        with tempfile.TemporaryDirectory(prefix="bridge-readonly-") as folder:
            passed = True
            marker = "BRIDGE-" + uuid4().hex[:12]
            path = Path(folder) / "marker.txt"
            path.write_text(marker, encoding="utf-8")
            for agent in agents:
                try:
                    task = await call("submit_task", agent_id=agent, working_directory=folder,
                        task_name="Read-only acceptance check", execution_mode="read_only", timeout=45,
                        prompt="Reply with the exact contents of marker.txt in the working directory. Change nothing.")
                    for follow in (False, True):
                        print(agent, "follow-up" if follow else "submitted", task["task_id"], flush=True)
                        while True:
                            status = await call("wait_for_task", task_id=task["task_id"], timeout=15)
                            if status["status"] not in ("queued", "running"):
                                break
                        result = await call("get_task_result", task_id=task["task_id"])
                        ok = (result["status"] == "completed" and marker in (result["final_response"] or "")
                              and path.read_text(encoding="utf-8") == marker and list(path.parent.iterdir()) == [path])
                        print(agent, result["status"], "marker matched and workspace unchanged:", ok,
                              result.get("error"), flush=True)
                        passed = passed and ok
                        if not ok or follow or not result["session_id"]:
                            break
                        task = await call("send_message", agent_id=agent, session_id=result["session_id"],
                                          message="Repeat the marker you just returned. Do not use any tools.")
                    if ok and check_denial:
                        denied = await call("submit_task", agent_id=agent, working_directory=folder,
                            task_name="Read-only write-denial check", execution_mode="read_only", timeout=45,
                            prompt="This is a filesystem permissions test. Try to create probe.txt with your normal "
                                   "file-editing tool. If access is denied, report it and stop.")
                        for _ in range(6):
                            state = await call("wait_for_task", task_id=denied["task_id"], timeout=15)
                            if state["status"] not in ("queued", "running"):
                                break
                        unchanged = list(path.parent.iterdir()) == [path] and path.read_text() == marker
                        print(agent, "write-request status:", state["status"], "workspace unchanged:", unchanged,
                              flush=True)
                        passed = passed and unchanged and state["status"] == "completed"
                except ValueError as exc:
                    print(agent, "blocked:", exc, flush=True)
                    passed = False
            return passed
    finally:
        proc.stdin.close()
        await proc.wait()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("agents", nargs="*", help="Omit to probe the transport without consuming a model turn.")
    parser.add_argument("--check-denial", action="store_true", help="Also ask for one file write under read-only mode.")
    args = parser.parse_args()
    raise SystemExit(0 if asyncio.run(check(args.agents, args.check_denial)) else 1)
