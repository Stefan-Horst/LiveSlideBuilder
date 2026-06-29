@echo off
REM Convenience launcher: runs setup.ps1 without changing your execution policy.
REM Double-click this file, or run:  setup.cmd  [-SkipOllama] [-SkipModelPrefetch]
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup.ps1" %*
pause
