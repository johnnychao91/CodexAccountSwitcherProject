"""Local Roster preferences. Only structured comparisons, never executable formulas."""
import asyncio
import json
import operator
import os
import tempfile

from . import budget, roles
from .catalog import _codex_image, discover
from .profile_manager import REPO, config_root, load_agents

OPS = {">": operator.gt, ">=": operator.ge, "<": operator.lt, "<=": operator.le, "=": operator.eq}
WINDOWS = ("minimum", "five_hour", "weekly")
PRIMARY = "primary:gpt"


def validate(settings, catalog):
    images = {i["Id"] for i in catalog["ImageOptions"]}
    sources = {i["Id"] for i in catalog["Sources"]}
    conditions = {i["Id"] for i in catalog["Sources"] if not i.get("TargetOnly")}
    if (not isinstance(settings, dict) or set(settings) - set(roles.ROLES.values()) != {"Image", "Rules"}
            or not isinstance(settings["Image"], str) or settings["Image"] not in images
            or not isinstance(settings["Rules"], list) or len(settings["Rules"]) > 32):
        raise ValueError("請確認生圖選項和規則數量（最多 32 條）。")
    for i, rule in enumerate(settings["Rules"], 1):
        if (not isinstance(rule, dict)
                or set(rule) - {"TaskFit"} != {"Enabled", "Source", "Window", "Operator", "Percent", "Target"}
                or rule.get("TaskFit") not in (None, "any", "opus_preferred", "large_frontend")
                or type(rule["Enabled"]) is not bool
                or any(not isinstance(rule[k], str) for k in ("Source", "Target", "Window", "Operator"))
                or rule["Source"] not in conditions or rule["Target"] not in sources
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
        agents = load_agents()
        secondary = agents.get("codex-secondary")
        rules = []
        if secondary and secondary.enabled and secondary.provider == "codex":
            rules.append({"Enabled": True, "Source": "codex-secondary:gpt", "Window": "minimum",
                          "Operator": ">", "Percent": 0, "Target": "codex-secondary:gpt"})
        return {"Image": "primary:image", "Rules": rules}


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


def choose(settings, catalog, mode="read_only", task_fit="general"):
    targets = {item["Id"]: item for item in catalog["Sources"]}
    skipped = []
    for number, rule in enumerate(settings["Rules"], 1):
        if not rule["Enabled"] or rule.get("TaskFit") not in (None, "any", task_fit):
            continue
        value = remaining(catalog["quotas"].get(rule["Source"], {}), rule["Window"])
        if value is None:
            skipped.append(f"第 {number} 條額度未知")
            continue
        if not OPS[rule["Operator"]](value, rule["Percent"]):
            continue
        key = rule["Target"]
        if key in catalog.get("paused", ()):
            return PRIMARY, "副帳號已到今日保留額度，改用主 Codex"
        target = targets[key]
        if (not target["Available"] or mode not in catalog["modes"].get(key, ())
                or (not target.get("TargetOnly") and (remaining(catalog["quotas"].get(key, {})) or 0) <= 0)):
            skipped.append(f"第 {number} 條目標不可用或額度不足")
            continue
        return key, "，".join(skipped + [f"第 {number} 條符合，使用 {target['Name']}"])
    return PRIMARY, "，".join(skipped + ["無適用規則，由主 Codex 處理"])


async def primary_quota():
    # Roster reads the signed-in account in its existing ephemeral UsageSession.
    from .setup import roster_exe
    exe = roster_exe(REPO)
    if os.name != "nt" or not exe:
        return {}
    try:
        proc = await asyncio.create_subprocess_exec(
            str(exe), "--primary-budget-quota", cwd=exe.parent, stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        try:
            out, _ = await asyncio.wait_for(proc.communicate(), 34)
        finally:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()
        payload = json.loads(out) if proc.returncode == 0 else {}
        if isinstance(payload, dict) and isinstance(payload.get("windows"), dict):
            return payload
    except (ValueError, TimeoutError, OSError):
        pass
    return {}


async def snapshot(agents):
    if "primary" in agents:
        raise ValueError("請將 Bridge 的 primary 代理改名，避免與主控混淆。")
    catalog, primary = await asyncio.gather(discover(agents), primary_quota())
    catalog["Sources"].insert(0, {"Id": PRIMARY, "Name": "主 Codex", "Available": True,
                                  "Note": "由目前的 Codex 對話處理，不切換登入帳號。"})
    catalog["quotas"][PRIMARY] = primary.get("windows", {})
    if primary.get("sample"):
        catalog.setdefault("samples", {})["primary"] = primary["sample"]
    catalog["modes"] = {a.id + ":gpt": a.modes if a.provider == "codex" else ("read_only",)
                        for a in agents.values()}
    for source in catalog["Sources"]:
        if source.get("TargetOnly") or source["Id"].endswith((":opus", ":sonnet", ":orchestrator", ":orchestrator-neon")):
            catalog["modes"][source["Id"]] = ("read_only",)
    catalog["modes"][PRIMARY] = ("read_only", "workspace_write")
    for source in catalog["Sources"]:
        if source.get("TargetOnly"):
            continue
        amount = remaining(catalog["quotas"][source["Id"]])
        source["Note"] += " 最低剩餘 " + (f"{amount:g}%" if amount is not None else "未知")
    return catalog


def account_states(ids, mapping, samples):
    accounts = []
    for alias, role in (("primary", "primary"), ("codex-secondary", "secondary")):
        physical = mapping[alias]
        ident = ids.get(physical)
        if not ident or (role == "secondary" and ident == ids.get(mapping["primary"])):
            continue
        sample = samples.get(physical) or {}
        if sample.get("account_id") == ident:
            row = budget.observe(ident, role, sample.get("has_five_hour"), sample.get("remaining"), sample.get("reset_at"))
        else:
            row = budget.state(ident, role)
        accounts.append(row)
    return accounts


def assigned_catalog(catalog, ids, mapping):
    result = roles.assign(catalog, mapping)
    rows = account_states(ids, mapping, catalog.get("samples", {}))
    paused = next((r["Account"] for r in rows if r["Paused"]), None)
    result["paused"] = {key + ":gpt" for key, physical in
                        {**{k: k for k in ids}, **mapping}.items() if paused and ids.get(physical) == paused}
    return result


async def budget_status(*, wake=False, rested=False):
    from .codex_quota import codex_quota_with_sample
    if wake:
        budget.wake(rested=rested)
    agents = load_agents()
    ids = roles.signed_in(agents)
    mapping = roles.bindings(read_settings(), ids)

    async def fetch(physical):
        if physical not in ids:
            return None
        if physical == "primary":
            return (await primary_quota()).get("sample")
        return (await codex_quota_with_sample(agents[physical]))[1]

    keys = list(dict.fromkeys(mapping.values()))
    samples = dict(zip(keys, await asyncio.gather(*(fetch(k) for k in keys))))
    current = roles.signed_in(agents)
    bindings = roles.bindings(read_settings(), current)
    rows = account_states(current, bindings, samples)
    day = budget.active_day()
    if any(row["Day"] != day for row in rows):
        rows = account_states(current, bindings, {})
        day = budget.active_day()
    return {"Day": day, "Accounts": [row for row in rows if row["Day"] == day], "Error": ""}


def quota_resets(request=None):
    """Read a local snapshot or edit one physical window with fresh profile bindings."""
    agents = load_agents()
    ids = roles.signed_in(agents)
    try:
        settings = read_settings()
        if not isinstance(settings, dict):
            raise ValueError("Invalid Roster preferences")
        mapped = roles.bindings(settings, ids)
        primary = ids.get(mapped["primary"])
        secondary = ids.get(mapped["codex-secondary"])
    except ValueError:
        # An unavailable pinned profile must not prevent unrelated provider edits.
        primary = secondary = None
        mapped = None
    day = budget.active_day()
    saved = None
    if request is not None:
        stale = {"Ok": False, "Error": "帳號或額度已變更，請重新整理。"}
        if not isinstance(request, dict) or "ResetAt" not in request:
            return stale
        owner, source = request.get("Owner"), request.get("Agent")
        pool, window = request.get("Pool"), request.get("Window")
        if not isinstance(owner, str) or not owner or not isinstance(source, str):
            return stale
        agent = agents.get(source)
        if owner.startswith("agent:"):
            if not agent or not agent.enabled or agent.provider != "antigravity" or owner != "agent:" + source:
                return stale
        else:
            # Empty source denotes a local vault row, verified by Roster before submission.
            if not budget._identity(owner) or (source and ids.get(source) != owner):
                return stale
            role = "primary" if owner == primary else "secondary" if owner == secondary else "unassigned"
            if not mapped or request.get("Role") != role or request.get("Day") != day:
                return stale
        if pool == "codex" and window == "weekly" and not owner.startswith("agent:"):
            saved = budget.set_weekly_reset(owner, role, day, request["ResetAt"])
            ok = bool(saved)
        else:
            ok = budget.set_line_reset(owner, pool, window, request["ResetAt"])
        if not ok:
            return {"Ok": False, "Error": "請確認額度與未來 7 天內的時間。"}
    return {"Ok": True, "Day": day, "Primary": primary, "Secondary": secondary,
            "Resets": budget.manual_resets(), "AccountState": saved}


def budget_action(command, request):
    if not isinstance(request, dict):
        return {"Ok": False, "Error": "無效的預算設定。"}
    ident, day = request.get("Account"), request.get("Day")
    ids = roles.signed_in(load_agents())
    mapped = roles.bindings(read_settings(), ids)
    primary, secondary = ids.get(mapped["primary"]), ids.get(mapped["codex-secondary"])
    if command == "budget-reset":
        if (not ident or ident not in (primary, secondary) or request.get("Window") != "weekly"
                or "ResetAt" not in request or not day):
            return {"Ok": False, "Error": "帳號或週期已變更，請重新整理。"}
        role = "primary" if ident == primary else "secondary"
        row = budget.set_weekly_reset(ident, role, day, request["ResetAt"])
        if not row:
            return {"Ok": False, "Error": "請重新整理並選擇未來 7 天內的時間。"}
        return {"Ok": True, "AccountState": row, "Error": ""}
    if command == "budget-allow":
        ok = bool(ident and ident == secondary and ident != primary and budget.allow_secondary(ident, day))
    elif command == "budget-ack":
        ok = bool(ident and ident in (primary, secondary) and budget.acknowledge(ident, day))
    else:
        ok = False
    return {"Ok": ok, "Error": "" if ok else "日期或角色已變更，請重新整理。"}


async def check_worker_budget(agent, *, refresh):
    if agent.provider != "codex":
        return
    ids = roles.signed_in(load_agents())
    ident = ids.get(agent.id)
    if not ident:
        return
    mapping = roles.bindings(read_settings(), ids)
    if ident != ids.get(mapping["codex-secondary"]) or ident == ids.get(mapping["primary"]):
        return
    row = budget.state(ident, "secondary")
    if refresh and not row["Paused"] and not row["Override"]:
        from .codex_quota import codex_quota_with_sample
        _, sample = await codex_quota_with_sample(agent)
        if sample and ident == sample.get("account_id"):
            row = budget.observe(ident, "secondary", sample.get("has_five_hour"), sample.get("remaining"), sample.get("reset_at"))
    if row["Paused"]:
        raise ValueError("副 Codex 今日已暫停。請使用主 Codex，或在 Roster 額度總覽手動開啟副帳號。")


async def page(raw=None):
    agents = load_agents()
    catalog = await snapshot(agents)
    ids = roles.signed_in(agents)
    output = roles.options(ids, agents)
    settings = {"Image": "primary:image", "Rules": []}
    error = ""
    parsed = None
    try:
        parsed = json.loads(raw) if raw is not None else read_settings()
        if not isinstance(parsed, dict):
            raise ValueError("無效的模型設定。")
        assigned = assigned_catalog(catalog, ids, roles.bindings(parsed, ids))
        settings = validate(parsed, assigned)
        catalog = assigned
        if raw is not None:
            save(settings)
    except (ValueError, RecursionError) as exc:
        error = str(exc) if type(exc) is ValueError else "設定無效，原檔未變更。"
        # Preserve valid preferences if a bound account subsequently signed out.
        if raw is None and isinstance(parsed, dict):
            try:
                settings = validate({k: parsed[k] for k in ("Rules", "Image")}, catalog)
            except (ValueError, KeyError):
                pass
    output.update({key: catalog[key] for key in ("ImageOptions", "Sources")})
    decision = choose(settings, catalog)[1]
    fits = {rule.get("TaskFit") for rule in settings["Rules"] if rule["Enabled"]}
    if fits.intersection({"large_frontend", "opus_preferred"}):
        previews = ["一般任務　" + decision]
        for fit, name in (("large_frontend", "大型網頁前端"), ("opus_preferred", "較適合 Opus 的任務")):
            if fit in fits:
                previews.append(name + "　" + choose(settings, catalog, task_fit=fit)[1])
        decision = "\n".join(previews)
    return {**output, "Settings": settings, "Decision": decision, "Error": error}


async def resolve(kind, target=None, mode="read_only", task_fit="general"):
    if task_fit not in ("general", "opus_preferred", "large_frontend") or (kind == "image" and task_fit != "general"):
        raise ValueError("Invalid task fit")
    if kind not in ("image", "gpt") or mode not in ("read_only", "workspace_write"):
        raise ValueError("Invalid routing request")
    agents = load_agents()
    settings = read_settings()
    if not isinstance(settings, dict):
        raise ValueError("Invalid Roster preferences")
    if "primary" in agents:
        raise ValueError("The primary role is reserved")
    pinned = any(settings.get(field) for field in roles.ROLES.values())
    ids = roles.signed_in(agents)
    mapping = roles.bindings(settings, ids)
    if kind == "image":
        if mode != "read_only":
            raise ValueError("Image generation requires read_only mode")
        key = target if target is not None else settings.get("Image")
        if not isinstance(key, str) or key.count(":") != 1 or not key.endswith(":image"):
            raise ValueError("Invalid image target")
        reason = None
    else:
        catalog = assigned_catalog(await snapshot(agents), ids, mapping)
        if target is None:
            key, reason = choose(validate({**settings, "Image": "primary:image"}, catalog), catalog, mode, task_fit)
        else:
            key, reason = target, "使用指定來源"
            if key in catalog["paused"]:
                raise ValueError("指定的副 Codex 今日已暫停，請在 Roster 手動開啟。")
            source = next((item for item in catalog["Sources"] if item["Id"] == key), None)
            if not source or not source["Available"]:
                if source and source.get("TargetOnly") and source.get("Note"):
                    raise ValueError("Claude Code unavailable. " + source["Note"])
                raise ValueError("Requested GPT model is unavailable")
            if mode not in catalog["modes"][key]:
                raise ValueError("Unsupported execution mode")

    role = key.split(":")[0]
    actual = mapping.get(role, role)
    if kind == "image" and ids.get(actual) and ids.get(actual) == ids.get(mapping["codex-secondary"]) and ids.get(actual) != ids.get(mapping["primary"]):
        rows = (await budget_status())["Accounts"]
        if any(row["Account"] == ids[actual] and row["Paused"] for row in rows):
            if target is not None:
                raise ValueError("指定的副 Codex 今日已暫停，請在 Roster 手動開啟。")
            role, key, actual = "primary", "primary:image", mapping["primary"]
            reason = "副帳號已到今日保留額度，改用主 Codex"
    result = {"target": key}
    if reason:
        result["reason"] = reason
    if pinned and role in mapping and ids.get(actual):
        if roles.signed_in(agents).get(actual) != ids[actual]:
            raise ValueError("Codex profile changed while routing. Refresh Roster.")
        result["_profile"] = ids[actual]
    if actual == "primary":
        result["action"] = "primary_image_tool" if kind == "image" else "primary"
        return result
    agent = agents.get(actual)
    if not agent or not agent.enabled or mode not in agent.modes:
        raise ValueError("Selected provider is unavailable")
    if kind == "image":
        if agent.provider == "codex":
            if not await _codex_image(agent):
                raise ValueError("The selected Codex CLI does not offer image generation")
        elif agent.provider != "antigravity":
            raise ValueError("Unsupported image provider")
    else:
        result["model"] = catalog["models"].get(key)
    return {**result, "action": "delegate", "agent_id": actual}
