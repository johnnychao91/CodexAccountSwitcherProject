@echo off
setlocal DisableDelayedExpansion
set "NoDefaultCurrentDirectoryInExePath=1"
set "ROOT=%~dp0"
if not exist "%ROOT%bridge_cli.py" goto incomplete
if not exist "%ROOT%ai_bridge\agents.example.toml" goto incomplete
if not exist "%ROOT%pyproject.toml" goto incomplete
set "PROBE=import sys,struct,tomllib;sys.exit(sys.version_info[:2] < (3,11) or struct.calcsize('P') != 8)"
py.exe -3 -I -c "%PROBE%" >nul 2>&1
if not errorlevel 1 goto launcher
python.exe -I -c "%PROBE%" >nul 2>&1
if errorlevel 1 goto missing
python.exe -I -X utf8 "%ROOT%bridge_cli.py" setup
goto done
:launcher
py.exe -3 -I -X utf8 "%ROOT%bridge_cli.py" setup
:done
if not errorlevel 1 exit /b 0
echo Setup failed. See docs\roster-setup.md
goto failed
:missing
echo Install Python 3.11+ x64 from https://www.python.org/downloads/windows/
echo Enable the Python launcher and Add python.exe to PATH. Then run this file again.
echo Or run: winget install -e --id Python.Python.3.12
goto failed
:incomplete
echo Extract the entire Roster ZIP first. Keep ai_bridge, bridge_cli.py and pyproject.toml together.
:failed
pause
exit /b 1
