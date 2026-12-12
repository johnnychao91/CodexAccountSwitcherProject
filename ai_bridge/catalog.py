"""Discover supported bridge targets without inventing model availability."""
import asyncio
import math
from pathlib import Path
import re
import tempfile

from .codex_quota import codex_quota
from .process_manager import run_process
from .profile_manager import agent_env
from .providers import claude, command_env, inspect_agent, validate_workspace
from .quota import google_quota

AGY_TEXT_TARGETS = (
    ("opus", " Claude Opus 5.5 Medium"),
    ("sonnet", " Claude Sonnet 5.5 Medium"),
    ("orchestrator", " Orchestrator (Carbon)"),
    ("orchestrator-neon", " Orchestrator (Gemini 4 Neon Extra High)"),
)


async def _not_cancelled():
    return False


async def _codex_image(agent):
    if not agent.executable:
        return False
    try:
        with tempfile.TemporaryDirectory(prefix="ai-bridge-features-") as cwd:
            validate_workspace(agent, Path(cwd))
            out, _, code, state = await run_process(
                [agent.executable, "features", "list"], Path(cwd),
                command_env(agent, "read_only", agent_env(agent)), None, 8, _not_cancelled, lambda _: None)
            return (code == 0 and state == "completed"
                    and bool(re.search(r"(?m)^image_generation\s+stable\s+true\s*$", out)))
    except (OSError, ValueError):
        return False


async def _agy_model(agent):
    models = {"gpt": None, "opus": None, "sonnet": None, "orchestrator": None, "orchestrator-neon": None}
    try:
        executable = Path(agent.executable) if agent.executable else None
        if not executable or not executable.is_absolute() or executable.suffix.lower() in {".cmd", ".bat", ".ps1"}:
            return models
        env = command_env(agent, "read_only", agent_env(agent))
        with tempfile.TemporaryDirectory(prefix="ai-bridge-models-") as directory:
            cwd = Path(directory)
            validate_workspace(agent, cwd)
            stdout, _, code, state = await run_process(
                [str(executable), "models"], cwd, env, None, 8, _not_cancelled, lambda _: None)
        if code != 0 or state != "completed":
            return models
        listed = set()
        for line in stdout.splitlines():
            line = re.sub(r"\x1b\[[0-9;]*m", "", line).strip().lstrip("│| ")
            first = re.split(r"\s+|[│|]", line, maxsplit=1)[0]
            listed.add(first)
            if models["gpt"] is None and re.fullmatch(r"gpt-[a-z0-9][a-z0-9._-]{0,123}", first):
                models["gpt"] = first
            for kind in ("opus", "sonnet"):
                if first == f"claude-{kind}-5-5-medium":
                    models[kind] = first
            if first == "gemini-pro-orchestrator":
                models["orchestrator"] = first
        if {"gemini-pro-orchestrator-neon", "gemini-4-neon-xhigh"} <= listed:
            models["orchestrator-neon"] = "gemini-pro-orchestrator-neon"
    except (OSError, ValueError, TypeError):
        pass
    return models


def _windows(rows, provider, pool="claude_gpt"):
    windows = {}
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        label = row.get("label", "")
        if not isinstance(label, str):
            continue
        if provider == "antigravity":
            pattern = r"gemini\s+models" if pool == "gemini" else r"claude\s+(?:and|&)\s+gpt\s+models"
            if not re.search(pattern, label, re.I):
                continue
            period = label.split("·", 1)[-1].lower()
            key = "five_hour" if re.search(r"five[ -]hour|5[ -]hour", period) else "weekly" if "weekly" in period else None
        else:
            key = {"5 小時": "five_hour", "每週": "weekly"}.get(label)
        if key:
            value = row.get("remaining")
            windows[key] = float(value) if type(value) in (int, float) and math.isfinite(value) and 0 <= value <= 100 else None
    return windows


def claude_note(probe):
    if probe.get("missing"):
        return "找不到可用的 Claude Code，請確認已安裝原生 CLI 或具官方簽章的桌面版內建 CLI。"
    prefix = "已偵測到桌面版內建 Claude Code。 " if probe.get("bundled") else ""
    if not probe.get("available") and not probe.get("version"):
        return prefix + "無法執行 Claude Code，請確認官方 CLI 可用。"
    if probe.get("authentication") == "required":
        return prefix + "CLI 尚未登入。請按「開啟 Claude Code 官方登入」。桌面版登入狀態可能不同。"
    if probe.get("authentication") != "authenticated":
        return prefix + "無法確認 CLI 訂閱登入，請檢查 Claude Code 設定。"
    if "read_only" not in probe.get("modes", []):
        return prefix + "無法確認唯讀選項，請更新 Claude Code 並檢查管理設定。"
    return prefix + "CLI 已登入，僅限文字。模型權限依訂閱而定，CLI 不提供剩餘額度。"


async def _one(agent):
    if agent.provider == "claude":
        enabled = agent.enabled and "read_only" in agent.modes
        try:
            probe = await inspect_agent(agent) if enabled else {}
        except (OSError, ValueError, RuntimeError):
            probe = {}
        ready = bool(probe.get("available") and probe.get("authentication") == "authenticated"
                     and "read_only" in probe.get("modes", []))
        note = claude_note(probe) if enabled else "已停用或未開放唯讀工作。"
        models = {name: name for name in claude.MODELS}
        sources = [{"Id": agent.id + ":" + name, "Name": agent.display_name + " " + name.title(),
                    "Available": ready, "TargetOnly": True, "Note": note,
                    "CanLogin": bool(enabled and agent.executable and probe.get("version"))} for name in models]
        return sources, None, models, {}, {}, None
    kinds = [("gpt", " GPT")]
    if agent.provider == "antigravity":
        kinds.extend(AGY_TEXT_TARGETS)
    if not agent.enabled or "read_only" not in agent.modes:
        def disabled(kind, name):
            return {"Id": agent.id + ":" + kind, "Name": agent.display_name + name,
                    "Available": False, "Note": "已停用或未開放唯讀工作。"}
        image = disabled("image", " Nano Banana 2") if agent.provider == "antigravity" else None
        sources = [disabled(kind, name) for kind, name in kinds]
        return sources, image, {}, {}, {}, None
    probe, quota, model = await asyncio.gather(
        inspect_agent(agent),
        codex_quota(agent, include_sample=True) if agent.provider == "codex" else google_quota(agent),
        _agy_model(agent) if agent.provider == "antigravity" else _codex_image(agent),
        return_exceptions=True)
    sample = None
    if agent.provider == "codex" and isinstance(quota, tuple) and len(quota) == 2:
        quota, sample = quota
    if not isinstance(probe, dict):
        probe = {}
    usable = bool(agent.enabled and probe.get("available") and "read_only" in probe.get("modes", []))
    if agent.provider == "antigravity" and isinstance(quota, list) and any(
            "請先登入" in row.get("note", "") for row in quota if isinstance(row, dict)):
        usable = False
    if probe.get("authentication") in ("required", "unauthenticated"):
        usable = False
    models = model if agent.provider == "antigravity" and isinstance(model, dict) else {}
    sources = []
    for kind, name in kinds:
        target = usable and (agent.provider == "codex" or isinstance(models.get(kind), str))
        note = ("此代理程式目前無法安全使用，請檢查安裝、登入及設定。" if not usable else
                "目前無法從官方模型清單確認此模型；仍可查看共用額度。" if not target else "可供橋接使用。")
        sources.append({"Id": agent.id + ":" + kind, "Name": agent.display_name + name, "Available": target, "Note": note})
    image = None
    if agent.provider == "antigravity":
        image = {"Id": agent.id + ":image", "Name": agent.display_name + " Nano Banana 2", "Available": usable,
                 "Note": "使用 Antigravity 生圖。" if usable else "此代理程式目前無法安全使用。"}
    elif model is True and probe.get("authentication") == "authenticated":
        image = {"Id": agent.id + ":image", "Name": agent.display_name + " 內建生圖",
                 "Available": usable, "Note": "使用此 Codex 設定檔的內建生圖工具。"}
    return sources, image, models, _windows(quota, agent.provider), _windows(quota, agent.provider, "gemini") if agent.provider == "antigravity" else {}, sample


async def discover(agents):
    selected = [agent for agent in agents.values() if agent.provider in {"codex", "antigravity", "claude"}]
    results = await asyncio.gather(*(_one(agent) for agent in selected))
    catalog = {"ImageOptions": [{"Id": "primary:image", "Name": "Codex 內建生圖", "Available": True,
                                 "Note": "使用目前主控的生圖工具，未指定固定版本。"}],
               "Sources": [], "models": {}, "quotas": {}, "samples": {}}
    for agent, (sources, image, models, quota, gemini_quota, sample) in zip(selected, results):
        if sample is not None:
            catalog["samples"][agent.id] = sample
        for source in sources:
            catalog["Sources"].append(source)
            catalog["models"][source["Id"]] = models.get(source["Id"].rsplit(":", 1)[-1])
            catalog["quotas"][source["Id"]] = (gemini_quota if source["Id"].endswith((":orchestrator", ":orchestrator-neon")) else quota).copy()
        if image:
            catalog["ImageOptions"].append(image)
    return catalog
