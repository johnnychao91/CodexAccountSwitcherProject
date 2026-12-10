"""Local Roster preferences. Only structured comparisons, never executable formulas."""
import asyncio
import json
import operator
import os
import tempfile

from .catalog import _codex_image, discover
from .profile_manager import REPO, config_root, load_agents

OPS = {">": operator.gt, ">=": operator.ge, "<": operator.lt, "<=": operator.le, "=": operator.eq}
WINDOWS = ("minimum", "five_hour", "weekly")
PRIMARY = "primary:gpt"


def validate(settings, catalog):
    images = {i["Id"] for i in catalog["ImageOptions"]}
    sources = {i["Id"] for i in catalog["Sources"]}
    if (not isinstance(settings, dict) or set(settings) != {"Image", "Rules"}
            or not isinstance(settings["Image"], str) or settings["Image"] not in images
            or not isinstance(settings["Rules"], list) or len(settings["Rules"]) > 32):
        raise ValueError("請確認生圖選項和規則數量（最多 32 條）。")
    for i, rule in enumerate(settings["Rules"], 1):
        if (not isinstance(rule, dict)
                or set(rule) != {"Enabled", "Source", "Window", "Operator", "Percent", "Target"}
                or type(rule["Enabled"]) is not bool
                or any(not isinstance(rule[k], str) for k in ("Source", "Target", "Window", "Operator"))
                or rule["Source"] not in sources or rule["Target"] not in sources
                or rule["Window"] not in WINDOWS or rule["Operator"] not in OPS
                or type(rule["Percent"]) not in (int, float) or not 0 <= rule["Percent"] <= 100):
            raise ValueError(f"第 {i} 條規則無效，請確認來源、條件、百分比與目標。")
    return settings


def read_settings():
    path = config_root() / "routing.json"
    try:
        with path.open("rb") as file:
            return json.loads(file.read(65537))
    except FileNotFoundError:
        return {"Image": "primary:image", "Rules": []}


def save(settings):
    path = config_root() / "routing.json"
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as file:
        temp = file.name
        file.write(json.dumps(settings, allow_nan=False).encode("ascii"))
    try:
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def remaining(windows, period="minimum"):
    values = list(windows.values()) if period == "minimum" else [windows.get(period)]
    if not values or any(type(v) not in (float, int) or not 0 <= v <= 100 for v in values):
        return None
    return min(values)


def choose(settings, catalog, mode="read_only"):
    targets = {item["Id"]: item for item in catalog["Sources"]}
    skipped = []
    for number, rule in enumerate(settings["Rules"], 1):
        if not rule["Enabled"]:
            continue
        value = remaining(catalog["quotas"].get(rule["Source"], {}), rule["Window"])
        if value is None:
            skipped.append(f"第 {number} 條額度未知")
            continue
        if not OPS[rule["Operator"]](value, rule["Percent"]):
            continue
        key = rule["Target"]
        target = targets[key]
        if (not target["Available"] or mode not in catalog["modes"].get(key, ())
                or (remaining(catalog["quotas"].get(key, {})) or 0) <= 0):
            skipped.append(f"第 {number} 條目標不可用或額度不足")
            continue
        return key, "，".join(skipped + [f"第 {number} 條符合，使用 {target['Name']}"])
    return PRIMARY, "，".join(skipped + ["無適用規則，由主 Codex 處理"])


async def primary_quota():
    # Roster reads the signed-in account in its existing ephemeral UsageSession.
    exe = REPO / "release" / "v1.6.35" / "CodexRoster.exe"
    if os.name != "nt" or not exe.is_file():
        return {}
    try:
        proc = await asyncio.create_subprocess_exec(
            str(exe), "--primary-quota", cwd=exe.parent, stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        try:
            out, _ = await asyncio.wait_for(proc.communicate(), 34)
        finally:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()
        windows = json.loads(out) if proc.returncode == 0 else {}
        if isinstance(windows, dict) and windows.keys() <= {"weekly", "five_hour"}:
            return windows
    except (ValueError, TimeoutError, OSError):
        pass
    return {}


async def snapshot(agents):
    if "primary" in agents:
        raise ValueError("請將 Bridge 的 primary 代理改名，避免與主控混淆。")
    catalog, windows = await asyncio.gather(discover(agents), primary_quota())
    catalog["Sources"].insert(0, {"Id": PRIMARY, "Name": "主 Codex", "Available": True,
                                  "Note": "由目前的 Codex 對話處理，不切換登入帳號。"})
    catalog["quotas"][PRIMARY] = windows
    catalog["modes"] = {a.id + ":gpt": a.modes if a.provider == "codex" else ("read_only",)
                        for a in agents.values()}
    catalog["modes"][PRIMARY] = ("read_only", "workspace_write")
    for source in catalog["Sources"]:
        amount = remaining(catalog["quotas"][source["Id"]])
        source["Note"] += " 最低剩餘 " + (f"{amount:g}%" if amount is not None else "未知")
    return catalog


async def page(raw=None):
    catalog = await snapshot(load_agents())
    output = {key: catalog[key] for key in ("ImageOptions", "Sources")}
    try:
        settings = validate(json.loads(raw) if raw is not None else read_settings(), catalog)
        if raw is not None:
            save(settings)
        return {**output, "Settings": settings, "Decision": choose(settings, catalog)[1], "Error": ""}
    except (ValueError, RecursionError):
        return {**output, "Settings": {"Image": "primary:image", "Rules": []}, "Decision": "",
                "Error": "設定無效或代理已移除。原檔未變更，請修正後再儲存。"}


async def resolve(kind, target=None, mode="read_only"):
    if kind not in ("image", "gpt") or mode not in ("read_only", "workspace_write"):
        raise ValueError("Invalid routing request")
    agents = load_agents()
    settings = read_settings() if target is None else {"Image": "primary:image", "Rules": []}
    if kind == "image":
        if mode != "read_only":
            raise ValueError("Image generation requires read_only mode")
        if not isinstance(settings, dict):
            raise ValueError("Invalid Roster preferences")
        key = target if target is not None else settings.get("Image")
        if key == "primary:image":
            return {"target": key, "action": "primary_image_tool"}
        if not isinstance(key, str) or not key.endswith(":image"):
            raise ValueError("Invalid image target")
        agent = agents.get(key.split(":")[0])
        if not agent or not agent.enabled or "read_only" not in agent.modes or key != agent.id + ":image":
            raise ValueError("Selected image provider is unavailable")
        if agent.provider == "codex":
            if not await _codex_image(agent):
                raise ValueError("The selected Codex CLI does not offer image generation")
        elif agent.provider != "antigravity":
            raise ValueError("Unsupported image provider")
        return {"target": key, "action": "delegate", "agent_id": agent.id}
    catalog = await snapshot(agents)
    if target is None:
        # A missing image provider must not break unrelated GPT decisions.
        if not isinstance(settings, dict):
            raise ValueError("Invalid Roster preferences")
        key, reason = choose(validate({**settings, "Image": "primary:image"}, catalog), catalog, mode)
    else:
        key, reason = target, "使用指定來源"
        if not any(item["Id"] == key and item["Available"] for item in catalog["Sources"]):
            raise ValueError("Requested GPT model is unavailable")
        if mode not in catalog["modes"][key]:
            raise ValueError("Unsupported execution mode")
    if key == PRIMARY:
        return {"target": key, "action": "primary", "reason": reason}
    return {"target": key, "action": "delegate", "agent_id": key.split(":")[0],
            "model": catalog["models"][key], "reason": reason}
