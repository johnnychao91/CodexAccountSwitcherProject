"""Bind Roster roles to already signed-in homes, without copying credentials."""
import base64
import hashlib
import json
import os
from pathlib import Path

ROLES = {"primary": "PrimaryProfile", "codex-secondary": "SecondaryProfile"}


def profile_metadata(home):
    """Match Account.Parse in src/Accounts/Core.cs. Metadata is not authentication."""
    if home is None:
        return "", ""
    path = Path(home) / "auth.json"
    try:
        if path.is_symlink() or path.stat().st_nlink != 1 or not path.is_file():
            return "", ""
        with path.open("rb") as stream:
            auth = json.loads(stream.read(1024 * 1024))
        if not isinstance(auth, dict) or auth.get("auth_mode", "") not in ("", "chatgpt") or auth.get("OPENAI_API_KEY"):
            return "", ""
        tokens = auth["tokens"]
        if not isinstance(tokens, dict) or not all(isinstance(tokens.get(k), str) and tokens[k].strip()
                for k in ("id_token", "access_token", "refresh_token", "account_id")):
            return "", ""
        _, payload, _ = tokens["id_token"].split(".")
        claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        subject = claims["sub"]
        auth_claims = claims.get("https://api.openai.com/auth", {})
        plan = auth_claims.get("chatgpt_plan_type", "") if isinstance(auth_claims, dict) else ""
        if isinstance(subject, str) and subject.strip():
            return hashlib.sha256((subject + "\n" + tokens["account_id"]).encode()).hexdigest().upper(), plan if isinstance(plan, str) else ""
    except (ValueError, KeyError, TypeError, OSError, RecursionError):
        pass
    return "", ""


def profile_id(home):
    return profile_metadata(home)[0]


def signed_in(agents):
    homes = {"primary": Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")}
    homes.update({a.id: a.profile_directory for a in agents.values()
                  if a.enabled and a.provider == "codex" and a.id != "primary"})
    return {key: ident for key, home in homes.items() if (ident := profile_id(home))}


def options(ids, agents):
    profiles = {}
    for key, ident in ids.items():
        name = "目前桌面登入" if key == "primary" else agents[key].display_name
        profiles.setdefault(ident, {"Id": ident, "Name": name, "Available": True, "Note": ""})
    return {"Profiles": list(profiles.values()), "EffectivePrimary": ids.get("primary", ""),
            "EffectiveSecondary": ids.get("codex-secondary", "")}


def bindings(settings, ids):
    result = {}
    for role, field in ROLES.items():
        selected = settings.get(field, "")
        if not isinstance(selected, str):
            raise ValueError("無效的 Codex 設定檔。")
        if not selected or selected == ids.get(role):
            result[role] = role
        else:
            match = next((key for key, ident in ids.items() if ident == selected), None)
            if not match:
                raise ValueError("指定的 Codex 設定檔已登出或無法使用，請重新選擇。")
            result[role] = match
    if any(settings.get(field) for field in ROLES.values()):
        first, second = (ids.get(result[role]) for role in ROLES)
        if first and first == second:
            raise ValueError("主、副 Codex 請選擇不同的設定檔。")
    return result


def assign(catalog, mapping):
    """Expose stable role IDs while moving availability, quota, and modes together."""
    data = dict(catalog)
    for group, kind in (("Sources", "gpt"), ("ImageOptions", "image")):
        choices = {o["Id"]: o for o in catalog[group]}
        assigned = []
        for role, actual in mapping.items():
            item = choices.get(actual + ":" + kind)
            if not item:
                continue
            name = "主 Codex" if role == "primary" else "副 Codex"
            assigned.append({**item, "Id": role + ":" + kind,
                             "Name": name + (" 內建生圖" if kind == "image" else "")})
        data[group] = assigned + [item for key, item in choices.items() if key.split(":")[0] not in ROLES]
    for group in ("quotas", "models", "modes"):
        data[group] = dict(catalog[group])
        for role, actual in mapping.items():
            key = actual + ":gpt"
            if key in catalog[group]:
                data[group][role + ":gpt"] = catalog[group][key]
            else:
                data[group].pop(role + ":gpt", None)
    return data
