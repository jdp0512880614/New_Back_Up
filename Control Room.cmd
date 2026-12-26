@echo off
cd /d "%~dp0"
".venv\Scripts\python.exe" -c "import anthropic, playwright" 2>nul || powershell -ExecutionPolicy Bypass -File setup.ps1
".venv\Scripts\python.exe" -m hive ui
pause
