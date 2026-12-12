"""Versioned, account-free interchange for built-in model routes only."""
import json

from . import routing
from .catalog import AGY_TEXT_TARGETS
from .profile_manager import config_root
from .providers.claude import MODELS
from .setup import replace_file

CATALOG = {
    "ImageOptions": [{"Id": name + ":image"} for name in ("primary", "codex-secondary", "antigravity")],
    "Sources": [{"Id": key} for key in ("primary:gpt", "codex-secondary:gpt", "antigravity:gpt")]
               + [{"Id": "antigravity:" + model} for model, _ in AGY_TEXT_TARGETS]
               + [{"Id": "claude:" + model, "TargetOnly": True} for model in MODELS],
}


def unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate JSON key")
    return result


def parse(data):
    if len(data) > 65536:
        raise ValueError("Routing file exceeds 64 KiB")
    try:
        value = json.loads(data.decode("utf-8-sig"), object_pairs_hook=unique)
    except RecursionError as exc:
        raise ValueError("Invalid nested routing data") from exc
    if not isinstance(value, dict):
        raise ValueError("Expected a routing object")
    return value


def portable(settings):
    if set(settings) != {"Image", "Rules"}:
        raise ValueError("Only Image and Rules are portable")
    return routing.validate(settings, CATALOG)


def export_preferences(path):
    local = config_root() / "routing.json"
    current = parse(local.read_bytes()) if local.exists() else routing.read_settings()
    settings = portable({k: current[k] for k in ("Image", "Rules") if k in current})
    with path.open("x", encoding="utf-8") as stream:
        json.dump({"Version": 1, **settings}, stream, indent=2, allow_nan=False)
    return {"exported": str(path)}


def import_preferences(path):
    with path.open("rb") as stream:
        settings = parse(stream.read(65537))
    version = settings.pop("Version", None)
    if type(version) is not int or version != 1:
        raise ValueError("Unsupported routing format")
    portable(settings)
    local = config_root() / "routing.json"
    original = local.read_bytes() if local.exists() else None
    merged = parse(original) if original is not None else {}
    merged.update(settings)
    data = json.dumps(merged, allow_nan=False).encode("ascii")
    if len(data) > 65536:
        raise ValueError("Merged routing file exceeds 64 KiB")
    backup = replace_file(local, data, original)
    return {"imported": str(local), "backup": backup}
