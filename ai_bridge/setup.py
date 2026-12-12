"""Interactive Windows setup. Keep all machine-specific state outside releases."""
import os
from pathlib import Path
import re
import struct
import subprocess
import sys
import tempfile

from .profile_manager import REPO, find_executable, init_config, load_agents, native_tool


def roster_exe(root=REPO):
    packaged = root / "CodexRoster.exe"
    if packaged.is_file():
        return packaged
    builds = {tuple(map(int, p.parent.name[1:].split("."))): p
              for p in (root / "release").glob("v*/CodexRoster.exe")
              if re.fullmatch(r"v\d+\.\d+\.\d+", p.parent.name) and p.is_file()}
    return builds[max(builds)] if builds else None


def replace_file(path, data, original):
    """Keep a unique local backup and reject stale edits before publishing."""
    if original == data:
        return None
    path.parent.mkdir(parents=True, exist_ok=True)
    backup = None
    if original is not None:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=path.name + ".", suffix=".bak",
                                         delete=False) as stream:
            stream.write(original)
            backup = stream.name
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temp = Path(stream.name)
    try:
        temp.write_bytes(data)
        if path.is_symlink() or (path.read_bytes() if path.exists() else None) != original:
            raise ValueError(f"File changed during setup. Please retry: {path}")
        if original is None and os.name == "nt":
            temp.rename(path)  # Windows refuses to replace a concurrently created file.
        else:
            temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)
    return backup


def initialize():
    python = Path(sys._base_executable).resolve()
    if sys.version_info < (3, 11) or struct.calcsize("P") != 8 or not python.is_file():
        raise ValueError("Install Python 3.11+ x64 and retry.")
    config = init_config()
    load_agents()
    path = Path(os.environ["LOCALAPPDATA"]) / "CodexRoster" / "bridge-python.txt"
    replace_file(path, str(python).encode("utf-8"), path.read_bytes() if path.exists() else None)
    return config


def framework_ready():
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                            r"SOFTWARE\Microsoft\NET Framework Setup\NDP\v4\Full") as key:
            return winreg.QueryValueEx(key, "Release")[0] >= 528040
    except OSError:
        return False


def interactive():
    from .registration import register
    from .portable import export_preferences, import_preferences

    if not framework_ready():
        print("請先安裝或修復 .NET Framework 4.8 後再開啟 Roster。")
        print("https://dotnet.microsoft.com/download/dotnet-framework/net48")
    print("Bridge 已初始化", initialize())
    print("Python", sys._base_executable)
    for name, exe, hint in (
        ("Git", native_tool("git"), "寫入任務需要 Git for Windows，請至 git-scm.com 安裝"),
        ("Codex", find_executable("codex"), "安裝官方 Codex 桌面版或原生 codex.exe"),
        ("Claude Code", find_executable("claude"), "選用，安裝原生版 winget install Anthropic.ClaudeCode"),
        ("Antigravity", find_executable("antigravity"), "選用，安裝官方 agy.exe"),
    ):
        print(name, exe or "未偵測到，" + hint)
    print("請在新電腦的 Roster 重新登入。副帳號請在此資料夾用 PowerShell 執行")
    print(f'& "{sys._base_executable}" -I .\\bridge_cli.py auth codex-secondary')
    print("Claude 請在模型路由頁新增並登入。請勿複製舊登入檔或 .venv。")
    while True:
        choice = input("\n[Enter] 開啟 Roster  [M] 註冊或修復 MCP  [E] 匯出路由  [I] 匯入路由  [Q] 離開\n> ").strip().lower()
        try:
            if not choice:
                exe = roster_exe()
                if not exe:
                    raise ValueError("找不到 CodexRoster.exe，請完整解壓縮或先建置開發版。")
                subprocess.Popen([str(exe)], cwd=exe.parent)
                return 0
            if choice == "q":
                return 0
            if choice == "m":
                print(register())
                print("請重新啟動 Codex 並開啟新對話。")
            if choice in ("e", "i"):
                path = Path(input("JSON 完整路徑（匯出請指定新檔）> ").strip().strip('"'))
                if choice == "e":
                    print(export_preferences(path))
                elif input("將取代本機模型規則與生圖選項，輸入 YES 確認 > ") == "YES":
                    print(import_preferences(path))
        except (ValueError, OSError, RuntimeError) as exc:
            print("操作失敗", exc)
