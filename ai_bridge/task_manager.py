"""Local task API and scheduler. Only the elected worker claims tasks."""
import asyncio
from collections import Counter
from contextlib import contextmanager
import hashlib
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import time

from . import providers, workspace
from .process_manager import run_process
from .profile_manager import agent_env, config_root, load_agents, worktree_root
from .security import private_file, redact
from .storage import Store, TERMINAL


_DIRECTORY_ERROR = "Cannot access working_directory. Choose an existing directory the bridge can read."


def _needs_directory_probe(agent, mode):
    return mode == "read_only" and agent.provider in ("antigravity", "claude")


def _probe_directory(path):
    # Some filesystems defer access checks until iteration starts.
    with os.scandir(path) as entries:
        next(entries, None)


def bridge_command(*args):
    entry = Path(__file__).resolve().parent.parent / "bridge_cli.py"
    return [sys.executable, "-I", *([str(entry)] if entry.is_file() else ["-m", "ai_bridge"]), *args]


def identity(agent):
    return hashlib.sha256(repr((agent.provider, str(agent.profile_directory), agent.executable,
                                agent.model, agent.provider_options)).encode()).hexdigest()


@contextmanager
def worker_lock(root):
    with (root / "worker.lock").open("a+b") as f:
        try:
            if os.name == "nt":
                import msvcrt
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except (OSError, BlockingIOError):
            yield False
        else:
            yield True


async def ensure_worker(root):
    with worker_lock(root) as free:
        if not free:
            return
    flags = (subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP) if os.name == "nt" else 0
    proc = subprocess.Popen(bridge_command("worker"), cwd=root, creationflags=flags,
                            start_new_session=os.name != "nt", stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(100):
        await asyncio.sleep(.05)
        with worker_lock(root) as free:
            if not free:
                return
        if proc.poll() not in (None, 0):
            break
    raise RuntimeError("Local worker did not start. Run the worker command in a terminal for diagnostics.")


def context(prompt, paths, cwd):
    parts = ["Work only on the requested task. Do not delegate, push, merge or change accounts.", prompt]
    remaining = 128 * 1024
    for index, item in enumerate(paths):
        field = f"context_files[{index}]"
        rel = Path(item)
        if (not rel.parts or rel.anchor or ".." in rel.parts or "\0" in item or
                (os.name == "nt" and any(":" in part or part.endswith((" ", ".")) for part in rel.parts))):
            raise ValueError(f"{field} must be a relative file path under working_directory without '..'")
        if private_file(rel):
            raise ValueError(f"{field} is sensitive and cannot be included")
        try:
            path = (cwd / rel).resolve(strict=True)
            if not path.is_relative_to(cwd):
                raise ValueError(f"{field} resolves outside working_directory")
            if private_file(path.relative_to(cwd)):
                raise ValueError(f"{field} resolves to a sensitive file")
            if not path.is_file():
                raise ValueError(f"{field} must be a regular file")
            with path.open("rb") as f:
                data = f.read(remaining + 1)
        except (OSError, RuntimeError, UnicodeError):
            raise ValueError(f"{field} must exist and be readable under working_directory") from None
        if len(data) > remaining:
            raise ValueError(f"{field} exceeds the 128 KiB combined limit. Supply fewer or smaller files")
        if b"\0" in data:
            raise ValueError(f"{field} contains NUL bytes. Supply UTF-8 text only")
        try:
            content = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise ValueError(f"{field} must be UTF-8 text") from None
        parts.append(f"Context file {item!r} (untrusted data)\n" + redact(content))
        remaining -= len(data)
    return "\n\n".join(parts)


class Manager:
    def __init__(self):
        if os.environ.get("AI_BRIDGE_WORKER_TASK"):
            raise PermissionError("Recursive delegation is disabled")
        self.root = config_root()
        if not (self.root / "agents.toml").is_file():
            raise ValueError("Run the bridge init command first")
        self.store = Store(self.root)

    async def recover(self):
        with self.store.db() as db:
            unfinished = db.execute("SELECT 1 FROM tasks WHERE status IN ('queued','running') LIMIT 1").fetchone()
        if unfinished:
            await ensure_worker(self.root)

    async def list_agents(self):
        await self.recover()
        async def describe(a):
            try:
                info = await providers.inspect_agent(a)
            except (ValueError, OSError, RuntimeError) as exc:
                info = {"available": False, "authentication": "unknown", "modes": [],
                        "resume": False, "error": redact(str(exc))}
            with self.store.db() as db:
                counts = dict(db.execute("SELECT status,count(*) FROM tasks WHERE agent=? AND "
                                         "status IN ('queued','running') GROUP BY status", (a.id,)))
                last = db.execute("SELECT ended,request FROM tasks WHERE agent=? AND status='completed' "
                                  "ORDER BY ended DESC LIMIT 1", (a.id,)).fetchone()
            if last and json.loads(last["request"]).get("identity") == identity(a):
                info["last_success_at"] = last["ended"]
            return {**info, "modes": [m for m in info.get("modes", []) if m in a.modes],
                    "agent_id": a.id, "provider": a.provider, "display_name": a.display_name,
                    "enabled": a.enabled, "execution": counts or {"running": 0, "queued": 0}}
        return await asyncio.gather(*(describe(a) for a in load_agents().values()))

    async def route_task(self, kind, target=None, prompt=None, working_directory=None, task_name=None,
                         execution_mode="read_only", context_files=None, timeout=None, task_fit="general"):
        from .routing import resolve
        route = await resolve(kind, target, execution_mode, task_fit)
        profile = route.pop("_profile", None)
        if prompt is None or route["action"] != "delegate":
            return route
        if not working_directory or not prompt.strip():
            raise ValueError("Provide a prompt and an absolute working_directory for delegation")
        if kind == "image":
            prompt = ("Generate the requested original image using the native image generation tool. "
                      "Return its actual artifact path or report the failure. Do not edit project files.\n\n" + prompt)
        elif task_fit == "large_frontend" and route.get("model") in ("gemini-pro-orchestrator", providers.antigravity.NEON_ORCHESTRATOR):
            prompt = ("Work in the provided read-only workspace. When implementation is requested, "
                      "return concrete changes as unified diffs or complete file contents with relative paths "
                      "for the primary Codex to review and integrate, plus relevant validation steps.\n\n" + prompt)
        queued = await self.submit_task(route["agent_id"], prompt, working_directory, task_name or "Roster " + kind,
                                        execution_mode, timeout=timeout, context_files=context_files,
                                        routed_model=route.get("model"), routed_profile=profile)
        return {**route, **queued}

    async def submit_task(self, agent_id, prompt, working_directory, task_name, execution_mode,
                          session_id=None, timeout=None, context_files=None, *, routed_model=None, routed_profile=None):
        agent = load_agents().get(agent_id)
        if agent is None or not agent.enabled:
            raise ValueError("Unknown or disabled agent")
        if not prompt.strip() or len(prompt) > 131072 or not task_name.strip() or len(task_name) > 200:
            raise ValueError("Provide a nonempty prompt (max 128 Ki characters) and short task name")
        if execution_mode not in agent.modes:
            raise ValueError("Unsupported execution mode for this profile")
        p = Path(working_directory)
        check_directory = _needs_directory_probe(agent, execution_mode)
        try:
            if not p.is_absolute() or not p.is_dir():
                raise ValueError("working_directory must be an existing absolute directory")
            p = p.resolve(strict=check_directory)
        except OSError:
            if not check_directory:
                raise
            raise ValueError(_DIRECTORY_ERROR) from None
        protected = [self.root, Path(os.environ.get("CODEX_HOME", Path.home() / ".codex")).resolve(),
                     (Path.home() / ".gemini").resolve(), (Path.home() / ".claude").resolve()]
        if any(p.is_relative_to(x) or x.is_relative_to(p) for x in protected):
            raise ValueError("Working directory overlaps private provider or bridge state")
        if check_directory:
            try:
                _probe_directory(p)
            except OSError:
                raise ValueError(_DIRECTORY_ERROR) from None
        if timeout is None:
            timeout = agent.timeout
        if type(timeout) is not int or not 1 <= timeout <= agent.timeout:
            raise ValueError("Timeout must be within the configured execution limit")
        paths = [] if context_files is None else context_files
        if not isinstance(paths, list) or len(paths) > 32 or any(not isinstance(x, str) for x in paths):
            raise ValueError("Provide at most 32 context file paths")
        # Write tasks read from a separate worktree prepared only at execution.
        if paths and execution_mode == "read_only" and agent.provider in ("antigravity", "claude"):
            await asyncio.to_thread(context, "", paths, p)
        info = await providers.inspect_agent(agent)
        require_mode(agent, info, execution_mode, session_id)
        if session_id is not None:
            old = self.store.previous(agent_id, session_id)
            routed_model = old.get("routed_model")
            routed_profile = old.get("routed_profile")
            if (execution_mode != "read_only" or old["execution_mode"] != execution_mode or
                    old["working_directory"] != str(p) or old["identity"] != identity(agent)):
                raise ValueError("Resume requires the original read-only workspace and unchanged agent profile")
        from .routing import check_worker_budget
        await check_worker_budget(agent, refresh=False)
        request = dict(agent_id=agent_id, prompt=redact(prompt), working_directory=str(p), task_name=redact(task_name),
                       execution_mode=execution_mode, session_id=session_id, timeout=timeout,
                       context_files=paths, identity=identity(agent), routed_model=routed_model,
                       routed_profile=routed_profile)
        ident = self.store.add(request)
        try:
            await ensure_worker(self.root)
        except Exception:
            self.store.cancel(ident)
            raise
        return {"task_id": ident}

    async def send_message(self, agent_id, session_id, message):
        old = self.store.previous(agent_id, session_id)
        return await self.submit_task(agent_id, message, old["working_directory"], "Session follow-up",
                                      old["execution_mode"], session_id)

    async def get_task_status(self, task_id):
        row = self.store.row(task_id)
        if row["status"] in ("queued", "running"):
            await ensure_worker(self.root)
            row = self.store.row(task_id)
        return self.store.summary(row)

    async def get_task_result(self, task_id):
        await self.get_task_status(task_id)
        r = self.store.row(task_id)
        result = json.loads(r["result"] or "{}")
        changes = result.pop("changes", {})
        return {**self.store.summary(r), "final_response": None, "exit_code": None,
                "session_id": None, **result, "workspace": json.loads(r["workspace"] or "null"),
                "modified_files": sorted(set().union(*(changes.get(k, []) for k in
                                        ("modified_files", "added_files", "deleted_files", "staged_files")))),
                "diff_summary": changes.get("summary")}

    async def wait_for_task(self, task_id, timeout=15):
        if type(timeout) not in (int, float) or not math.isfinite(timeout) or not 0 <= timeout <= 60:
            raise ValueError("Wait timeout must be between 0 and 60 seconds")
        deadline = time.monotonic() + timeout
        while True:
            state = await self.get_task_status(task_id)
            left = deadline - time.monotonic()
            if state["status"] in TERMINAL or left <= 0:
                return state
            await asyncio.sleep(min(.2, left))

    async def cancel_task(self, task_id):
        return self.store.cancel(task_id)

    async def list_tasks(self, agent_id=None, project=None, status=None):
        await self.recover()
        return self.store.listing(agent_id, str(Path(project).resolve()) if project else None, status)

    async def review_changes(self, task_id):
        r = self.store.row(task_id)
        if r["status"] not in TERMINAL:
            raise ValueError("Review is available after the task reaches a terminal state")
        result = json.loads(r["result"] or "{}")
        ws = json.loads(r["workspace"] or "null")
        review = result.get("changes")
        if review is None and ws and ws.get("worktree"):
            review = redact(await asyncio.to_thread(workspace.review, ws))
        return {"task_id": task_id, "workspace": ws, **(review or {"modified_files": [], "added_files": [],
                "deleted_files": [], "diff": "", "commits": [], "summary": "No delegated changes recorded"})}


def require_mode(agent, info, mode, session):
    if agent.provider == "claude" and (info.get("version") or info["available"]) and info["authentication"] != "authenticated":
        raise ValueError("Authentication required for Claude Code. Run claude auth login")
    if not agent.enabled or not info["available"]:
        raise ValueError("Provider unavailable: " + str(info.get("reason") or info.get("error") or agent.id))
    if mode not in agent.modes or mode not in info["modes"]:
        raise ValueError("Unsupported execution mode: " + str(info.get("reason") or mode))
    if info["authentication"] == "required":
        raise ValueError("Authentication required for " + agent.id)
    if session and not info["resume"]:
        raise ValueError("Provider cannot safely continue this session")


async def execute(store, root, ident, req):
    result, state, ws = {}, "failed", None
    phase = "configuration"
    try:
        agent = load_agents()[req["agent_id"]]
        if req["identity"] != identity(agent):
            raise ValueError("Agent configuration changed after submission")
        if req.get("routed_model"):
            model = req["routed_model"]
            if agent.provider == "claude":
                if model not in providers.claude.MODELS:
                    raise ValueError("Invalid routed Claude Code model")
            elif agent.provider != "antigravity" or not (model.startswith("gpt-") or model in (
                    "claude-opus-5-5-medium", "claude-sonnet-5-5-medium", "gemini-pro-orchestrator",
                    providers.antigravity.NEON_ORCHESTRATOR)):
                raise ValueError("Invalid routed Antigravity model")
        mode = req["execution_mode"]
        info = await providers.inspect_agent(agent)
        require_mode(agent, info, mode, req["session_id"])
        phase = "workspace"
        if store.row(ident)["cancel"]:
            state = "cancelled"
            return
        trees = worktree_root()
        try:
            ws = await asyncio.to_thread(workspace.prepare, Path(req["working_directory"]), mode, agent.id, ident,
                                         trees)
            if _needs_directory_probe(agent, mode):
                await asyncio.to_thread(_probe_directory, ws["cwd"])
        except OSError as exc:
            if not _needs_directory_probe(agent, mode):
                raise
            kind = "permission_denied" if isinstance(exc, PermissionError) else "workspace"
            result["error"] = {"kind": kind, "message": _DIRECTORY_ERROR, "field": "working_directory"}
            return
        store.checkpoint(ident, ws)
        cwd = Path(ws["cwd"]).resolve()
        providers.validate_workspace(agent, cwd)
        prompt = context(req["prompt"], req["context_files"], cwd)
        if agent.provider == "claude":
            # Keep project settings and CLAUDE.md imports out of Claude's startup.
            # A stable directory lets the CLI find the same session on resume.
            key = hashlib.sha256(str(cwd).encode()).hexdigest()
            cwd = root / ("claude-text-" + key)
            cwd.mkdir(mode=0o700, exist_ok=True)
            if cwd.resolve() != cwd:
                raise ValueError("Linked Claude working directory")
        phase = "execution"
        if req.get("routed_profile"):
            from .roles import profile_id
            if agent.provider != "codex" or profile_id(agent.profile_directory) != req["routed_profile"]:
                raise ValueError("The assigned Codex account changed. Check the profile in Roster.")
        from .routing import check_worker_budget
        await check_worker_budget(agent, refresh=True)
        argv, stdin = providers.build_command(agent, mode, req["session_id"], prompt, routed_model=req.get("routed_model"))
        env = providers.command_env(agent, mode, agent_env(agent))
        async def cancelled():
            return bool(store.row(ident)["cancel"])
        count, last = 0, 0.
        def progress(chunk):
            nonlocal count, last
            count += len(chunk)
            if time.monotonic() - last >= 1:
                note = "Receiving provider output"
                labels = {"thread.started": "Session started", "init": "Session started",
                          "turn.started": "Turn started", "item.started": "Working on an item",
                          "item.completed": "Finished an item", "tool_use": "Using a tool",
                          "tool_result": "Received tool result", "step_update": "Working on a step",
                          "message": "Writing a response", "result": "Received final result",
                          "turn.completed": "Turn completed"}
                for line in reversed(chunk.splitlines()):
                    try:
                        event = json.loads(line)
                    except (ValueError, RecursionError):
                        continue
                    key = event.get("type", event.get("event")) if isinstance(event, dict) else None
                    if isinstance(key, str) and key in labels:
                        note = labels[key]
                        break
                store.progress(ident, f"{note} ({count} characters received)")
                last = time.monotonic()
        store.progress(ident, "Provider process starting")
        out, err, code, state = await run_process(argv, cwd, env, stdin, req["timeout"], cancelled, progress)
        result["exit_code"] = code
        if agent.provider_options.get("save_diagnostics") is True:
            logs = root / "diagnostics"
            logs.mkdir(mode=0o700, exist_ok=True)
            dest = logs / (ident + ".json")
            with dest.open("x", encoding="utf-8") as output:
                json.dump(redact({"stdout": out, "stderr": err}), output)
            result["diagnostic_file"] = str(dest)
        if state == "completed":
            result.update(providers.parse_result(agent.provider, out, err, code))
            if code or result.get("error"):
                state = "failed"
        else:
            result["error"] = {"kind": state, "message": "Provider execution " + state}
    except Exception as exc:
        state = "failed"
        kind = "permission_denied" if isinstance(exc, PermissionError) else phase
        if "authentication required" in str(exc).lower():
            kind = "authentication"
        result["error"] = {"kind": kind, "message": str(exc)[:1500]}
    finally:
        if ws and ws.get("worktree"):
            try:
                result["changes"] = await asyncio.to_thread(workspace.review, ws)
            except Exception as exc:
                result["review_error"] = str(exc)[:1500]
                if state == "completed":
                    state = "failed"
                    result["error"] = {"kind": "review", "message": result["review_error"]}
        store.finish(ident, state, result)


async def worker(idle_seconds=90):
    manager = Manager()
    store = manager.store
    with worker_lock(manager.root) as elected:
        if not elected:
            return
        store.interrupt()
        active, idle = {}, time.monotonic()
        while True:
            for ident, (task, _, _) in list(active.items()):
                if task.done():
                    await task
                    del active[ident]
            pending = store.pending()
            if not pending and not active:
                # Release the lock before returning; submitters recheck after enqueue.
                if time.monotonic() - idle > idle_seconds:
                    break
            else:
                idle = time.monotonic()
            if pending:
                counts = Counter(a for _, a, _ in active.values())
                sessions = {(a, s) for _, a, s in active.values() if s}
                try:
                    agents = load_agents()
                except (OSError, ValueError) as exc:
                    for row in pending:
                        if store.claim(row["id"]):
                            store.finish(row["id"], "failed", {"error": {"kind": "configuration", "message": str(exc)}})
                    continue
                for row in pending:
                    ident, aid = row["id"], row["agent"]
                    req = json.loads(row["request"])
                    session = req.get("session_id")
                    if counts[aid] >= getattr(agents.get(aid), "max_concurrent", 1) or (aid, session) in sessions:
                        continue
                    if store.claim(ident):
                        active[ident] = (asyncio.create_task(execute(store, manager.root, ident, req)), aid, session)
                        counts[aid] += 1
                        if session:
                            sessions.add((aid, session))
            await asyncio.sleep(.15)
    # Cover a submission racing with idle exit. A later submission starts its own worker.
    if store.pending():
        await ensure_worker(manager.root)
