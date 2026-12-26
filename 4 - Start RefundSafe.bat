@echo off
rem Starts RefundSafe with sample payments and opens it in the browser.
start "" /b cmd /c "timeout /t 8 /nobreak >nul & start http://localhost:8160"
wsl --cd "%~dp0." bash ./scripts/start.sh
pause
