@echo off
rem Sets up RefundSafe in WSL Ubuntu, then runs the tests.
wsl --cd "%~dp0." bash -c "./scripts/setup.sh && ./scripts/test.sh"
pause
