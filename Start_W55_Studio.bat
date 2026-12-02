@echo off
rem Copyright (C) 2026 W55 Studio contributors
rem SPDX-License-Identifier: GPL-3.0-only
rem This program is distributed WITHOUT ANY WARRANTY; see LICENSE for details.
setlocal
cd /d "%~dp0"
set PYTHONUTF8=1
if not exist ".venv\Scripts\python.exe" (
  py -3.12 -m venv .venv 2>nul
  if errorlevel 1 py -3.13 -m venv .venv 2>nul
  if errorlevel 1 python -m venv .venv
  if errorlevel 1 goto failed
)
if not exist ".venv\installed.ok" (
  ".venv\Scripts\python.exe" -m pip install --no-cache-dir -r requirements.txt
  if errorlevel 1 goto failed
  echo installed>".venv\installed.ok"
)
rem Install the small optional drag-and-drop package independently of installed.ok.
".venv\Scripts\python.exe" -c "import tkinterdnd2; from tkinterdnd2 import TkinterDnD; assert hasattr(TkinterDnD, 'require')" >nul 2>&1
if errorlevel 1 (
  ".venv\Scripts\python.exe" -m pip install --no-cache-dir --no-deps tkinterdnd2==0.7.0
  if errorlevel 1 echo Drag-and-drop setup failed. Open photo^(s^) will still work.
)
".venv\Scripts\python.exe" setup_formats.py %*
set "W55_AI_SETUP_FAILED="
".venv\Scripts\python.exe" setup_ai.py %*
if not "%ERRORLEVEL%"=="0" (
  set "W55_AI_SETUP_FAILED=1"
  echo Optional AI setup failed. Starting W55 Studio without AI.
)
".venv\Scripts\python.exe" w55_studio.py
if errorlevel 1 goto failed
exit /b 0
:failed
echo Setup or execution failed. Check Python and the error above.
pause
exit /b 1
