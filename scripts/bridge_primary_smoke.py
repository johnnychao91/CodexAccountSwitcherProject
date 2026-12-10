"""Explicit live test consuming one primary Codex turn and one delegated turn."""
import argparse
import asyncio
import json
import os
from pathlib import Path
import sys
import tempfile
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ai_bridge.process_manager import run_process
from ai_bridge.profile_manager import config_root, find_executable
from ai_bridge.providers import parse_result
from ai_bridge.storage import Store


async def verify(agent):
    exe = find_executable("codex")
    if not exe:
        raise ValueError("Primary Codex CLI not found")
    with tempfile.TemporaryDirectory(prefix="primary-bridge-check-") as tmp:
        project = Path(tmp).resolve()
        marker = "bridge-" + uuid4().hex
        (project / "marker.txt").write_text(marker, encoding="utf-8")
        name = "primary-smoke-" + uuid4().hex[:12]
        prompt = (f"Use only local-ai-bridge MCP tools for this acceptance check. "
                  f"Call submit_task with agent_id={agent!r}, task_name={name!r}, "
                  f"execution_mode='read_only', working_directory={str(project)!r}, timeout=60, "
                  "and prompt='Read marker.txt and return its exact contents. Do not change files.' "
                  "Use wait_for_task and get_task_result on the returned ID. Reply with the delegated "
                  "result. Do not read the file yourself. If the MCP tools are unavailable report that.")
        async def cancelled():
            return False
        out, err, code, state = await run_process([exe, "exec", "--ephemeral", "--sandbox", "read-only",
            "--skip-git-repo-check", "--json", "-"], project, os.environ.copy(), prompt.encode(), 150,
            cancelled, lambda _: None)
        parsed = parse_result("codex", out, err, code)
        history = Store(config_root()).listing(agent_id=agent, project=str(project))
        rows = [r for r in history if r["task_name"] == name]
        ok = bool(rows and rows[0]["status"] == "completed" and marker in (parsed["final_response"] or ""))
        print(json.dumps({"primary_process": state, "exit_code": code, "error": parsed.get("error"),
                          "response_if_blocked": None if ok else parsed.get("final_response"),
                          "delegated_task": rows[0]["task_id"] if rows else None, "passed": ok}))
        return 0 if ok else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("agent", choices=("antigravity", "codex-secondary", "gemini"))
    raise SystemExit(asyncio.run(verify(parser.parse_args().agent)))
