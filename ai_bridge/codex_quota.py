"""Read ChatGPT quota from a separate Codex profile using app-server."""
import asyncio
from datetime import datetime
import json
import math
from pathlib import Path

from .profile_manager import agent_env, config_root
from .roles import profile_id
from .quota import quota_token


def _unknown(note):
    return [{"label": "Codex", "remaining": None, "reset": "", "note": note}]


def _parse(result):
    if not isinstance(result, dict):
        return _unknown("用量資料格式無效")
    buckets = result.get("rateLimitsByLimitId")
    if not isinstance(buckets, dict):
        bucket = result.get("rateLimits")
        buckets = {"codex": bucket} if isinstance(bucket, dict) else {}
    rows = []
    for key, bucket in buckets.items():
        if not isinstance(bucket, dict):
            continue
        name = bucket.get("limitName") or bucket.get("limitId") or key
        if not isinstance(name, str):
            continue
        for slot in ("primary", "secondary"):
            window = bucket.get(slot)
            if not isinstance(window, dict):
                continue
            minutes = window.get("windowDurationMins")
            if type(minutes) not in (int, float) or not math.isfinite(minutes) or minutes <= 0:
                duration = "用量視窗"
            elif minutes == 300:
                duration = "5 小時"
            elif minutes == 10080:
                duration = "每週"
            else:
                duration = f"{minutes:g} 分鐘"
            label = duration if key == "codex" else f"{name}（{duration}）"
            used = window.get("usedPercent")
            valid = type(used) in (int, float) and math.isfinite(used) and 0 <= used <= 100
            remaining = 100 - used if valid else None
            reset = ""
            timestamp = window.get("resetsAt")
            if type(timestamp) in (int, float) and math.isfinite(timestamp):
                try:
                    reset = datetime.fromtimestamp(timestamp).astimezone().isoformat(timespec="minutes")
                except (ValueError, OverflowError, OSError):
                    pass
            limit = bucket.get("limitId") or key
            pool = "codex" if key == limit == "codex" else "limit:" + quota_token(limit)
            period = ("five_hour" if minutes == 300 else "weekly" if minutes == 10080 else
                      "minutes:" + quota_token(float(minutes)) if type(minutes) in (int, float)
                      and math.isfinite(minutes) and minutes > 0 else slot)
            rows.append({"pool": pool, "window": period, "label": label, "remaining": remaining, "reset": reset,
                         "note": "已取得用量" if valid else "剩餘用量未知"})
    return rows or _unknown("目前沒有可用的用量資料，請確認已登入 ChatGPT")


def _sample(result, identity):
    if not identity or not isinstance(result, dict):
        return None
    buckets = result.get("rateLimitsByLimitId")
    bucket = buckets.get("codex") if isinstance(buckets, dict) else result.get("rateLimits")
    if not isinstance(bucket, dict) or bucket.get("limitId") not in (None, "", "codex"):
        return None
    durations = []
    for slot in ("primary", "secondary"):
        window = bucket.get(slot)
        if window is None:
            continue
        duration = window.get("windowDurationMins") if isinstance(window, dict) else None
        durations.append(duration if type(duration) in (int, float) and math.isfinite(duration) and duration > 0 else None)
    has_five_hour = True if 300 in durations else None if None in durations else False
    for slot in ("primary", "secondary"):
        window = bucket.get(slot)
        if not isinstance(window, dict) or type(window.get("windowDurationMins")) not in (int, float) or window.get("windowDurationMins") != 10080:
            continue
        used, reset = window.get("usedPercent"), window.get("resetsAt")
        if type(used) not in (int, float) or not 0 <= used <= 100:
            return None
        reset_at = None
        if type(reset) in (int, float):
            try:
                reset_at = datetime.fromtimestamp(reset).astimezone().isoformat(timespec="seconds")
            except (ValueError, OverflowError, OSError):
                pass
        return {"remaining": 100 - used, "reset_at": reset_at, "account_id": identity, "has_five_hour": has_five_hour}
    return None


async def codex_quota(agent, include_sample=False):
    result = await _read_quota(agent, include_sample)
    return result if include_sample else result[0]


async def codex_quota_with_sample(agent):
    return await codex_quota(agent, include_sample=True)


async def _read_quota(agent, include_sample):
    if agent.provider != "codex" or not agent.profile_directory:
        return _unknown("需要獨立的 Codex 設定檔"), None
    if not agent.executable:
        return _unknown("找不到 Codex 執行檔"), None
    process = None
    try:
        before = profile_id(agent.profile_directory) if include_sample else ""
        env = agent_env(agent)
        cwd = config_root() / "login"
        cwd.mkdir(parents=True, exist_ok=True)
        process = await asyncio.create_subprocess_exec(
            agent.executable, "app-server", "--listen", "stdio://", cwd=str(cwd), env=env,
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL, limit=2 * 1024 * 1024)

        async def send(message):
            process.stdin.write((json.dumps(message, ensure_ascii=True) + "\n").encode())
            await process.stdin.drain()

        async def response(expected):
            while True:
                line = await process.stdout.readline()
                if not line:
                    raise ValueError("server closed")
                message = json.loads(line)
                if not isinstance(message, dict):
                    raise ValueError("invalid response")
                if message.get("method") and "id" in message:
                    await send({"id": message["id"], "error": {"code": -32601, "message": "Method not supported"}})
                    continue
                if message.get("id") == expected:
                    if "error" in message:
                        raise ValueError("request failed")
                    return message.get("result")

        async def exchange():
            await send({"id": 1, "method": "initialize", "params": {"clientInfo": {
                "name": "ai_bridge", "title": "AI Bridge", "version": "1.0"}}})
            if not isinstance(await response(1), dict):
                raise ValueError("initialization failed")
            await send({"method": "initialized"})
            await send({"id": 2, "method": "account/rateLimits/read"})
            result = await response(2)
            after = profile_id(agent.profile_directory) if include_sample else ""
            sample = _sample(result, before) if before and before == after else None
            return _parse(result), sample

        return await asyncio.wait_for(exchange(), timeout=30)
    except (OSError, ValueError, TypeError, asyncio.TimeoutError, asyncio.LimitOverrunError):
        return _unknown("無法取得用量，請確認 Codex 已登入並稍後重試"), None
    finally:
        if process is not None:
            if process.returncode is None:
                try:
                    process.kill()
                except ProcessLookupError:
                    pass
            await process.wait()
