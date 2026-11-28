@echo off
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0start-bridge.ps1" -AllowInput -Ttl 1800 -Idle 300
set "launcher_exit=%errorlevel%"
if not "%launcher_exit%"=="0" pause
exit /b %launcher_exit%
