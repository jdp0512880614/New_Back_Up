@echo off
"%~dp0.venv\Scripts\python.exe" -c "import anthropic, playwright" 2>nul || powershell -ExecutionPolicy Bypass -File "%~dp0setup.ps1"
"%~dp0.venv\Scripts\python.exe" -m hive %*
