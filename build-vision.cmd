@echo off
setlocal
rem Run from an x64 Native Tools Command Prompt, or another MSVC x64 environment.
where cl.exe >nul 2>&1
if errorlevel 1 (
  echo MSVC not found. Open an x64 Native Tools Command Prompt and try again.
  exit /b 1
)
cd /d "%~dp0"
cl /nologo /utf-8 /std:c++17 /EHsc /O2 /fp:fast /W4 /MT /DUNICODE /D_UNICODE vision.cpp /Fe:vision.exe /link windowscodecs.lib ole32.lib
