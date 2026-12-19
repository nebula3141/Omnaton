@echo off
title Omnaton bot
cd /d "%~dp0"
start "" /b "%LOCALAPPDATA%\Programs\Ollama\ollama app.exe"
REM One bot at a time. If it is already running (e.g. started hidden by a startup task),
REM this window shows its live log instead, and takes over as the bot if that one ever stops.
REM Closing a log window does not stop the bot. Logs are also kept in logs\bot.log.
:run
uv run omnaton bot
if %errorlevel%==3 goto watch
echo.
echo The bot stopped. Restarting in 10 seconds... (close this window to stop it)
timeout /t 10 /nobreak >nul
goto run
:watch
uv run omnaton log
goto run
