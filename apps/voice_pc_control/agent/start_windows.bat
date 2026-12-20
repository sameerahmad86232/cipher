@echo off
setlocal
title Voice PC Control Agent

cd /d "%~dp0\.."

if not exist "agent\.venv\Scripts\python.exe" (
    echo [Setup] Creating Python virtual environment...
    python -m venv agent\.venv
    if errorlevel 1 (
        echo [Error] Python 3.10+ is required. Install from https://www.python.org/
        pause
        exit /b 1
    )
    echo [Setup] Installing dependencies...
    agent\.venv\Scripts\python.exe -m pip install --upgrade pip
    agent\.venv\Scripts\pip.exe install -r agent\requirements.txt
)

echo.
echo [Tip] If your phone cannot connect over hotspot, run these two commands ONCE in Admin Command Prompt:
echo   netsh advfirewall firewall add rule name="VoicePCControl-TCP" dir=in action=allow protocol=TCP localport=8765 profile=private
echo   netsh advfirewall firewall add rule name="VoicePCControl-UDP" dir=in action=allow protocol=UDP localport=8766 profile=private
echo.

agent\.venv\Scripts\python.exe -m agent.main %*
pause
