@echo off
cd /d "%~dp0"
start "" pythonw -m ashare daemon
echo daemon started. log: logs\daemon.log
exit /b 0