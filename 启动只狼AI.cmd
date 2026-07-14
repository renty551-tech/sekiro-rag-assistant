@echo off
chcp 65001 >nul
title 只狼百科 AI 启动器
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" "start_sekiro_project.py"
) else (
  python "start_sekiro_project.py"
)
if errorlevel 1 (
  echo.
  echo 启动失败，请保留此窗口并检查上方提示。
  pause
)
