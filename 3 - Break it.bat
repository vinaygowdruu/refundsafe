@echo off
rem The full failure test: 5 runs of 1,000 payments. About 6 minutes.
wsl --cd "%~dp0." bash ./scripts/break_it.sh
pause
