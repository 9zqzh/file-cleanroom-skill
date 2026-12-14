@echo off
chcp 65001 >nul
set "PYTHONUTF8=1"
set "PYTHONPATH=%~dp0;%PYTHONPATH%"
if exist "%~dp0.venv\Scripts\python.exe" (
  "%~dp0.venv\Scripts\python.exe" -m cleanroom %*
) else (
  python -m cleanroom %*
)
exit /b %ERRORLEVEL%
