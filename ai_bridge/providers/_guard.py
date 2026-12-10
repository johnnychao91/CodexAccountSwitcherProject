"""Reject provider configuration paths the bridge cannot safely override."""
import os
from pathlib import Path


def reject_paths(root: Path, paths, provider: str):
    for relative in paths:
        try:
            (root / relative).lstat()
        except FileNotFoundError:
            continue
        raise ValueError(f"{provider} cannot safely use {relative} in this configuration")


def windows_program_data() -> Path:
    directory = Path(os.environ.get("ProgramData") or "")
    if not directory.is_absolute():
        raise ValueError("Windows ProgramData is unavailable; cannot verify administrator configuration")
    return directory
