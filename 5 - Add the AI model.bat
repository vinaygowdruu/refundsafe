@echo off
rem Adds the small AI model that reads customer messages (optional).
wsl --cd "%~dp0." bash ./scripts/get_model.sh
pause
