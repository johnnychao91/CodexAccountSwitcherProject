"""Helpers for CLI structured event streams."""
import json


def json_objects(stdout: str):
    for line in stdout.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict):
            yield event


def text_field(value):
    return value if isinstance(value, str) else None
