@echo off
rem Run Tests.bat: runs every test and check, and writes the test report. Double-click it.
rem The report is saved in docs\test-reports\README.md. Linux twin: run_tests.sh
setlocal
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" goto run
echo The project is not set up yet. Double-click Setup.bat first.
echo.
pause
exit /b 1

:run
echo === I2SE Ex3: all tests ===
echo.
".venv\Scripts\python.exe" tools\test_report.py %*
set "RESULT=%errorlevel%"
echo.
if "%RESULT%"=="0" goto green
echo Something FAILED. The lines marked FAIL above say what.
echo.
pause
exit /b %RESULT%

:green
echo ALL GREEN. The report is in docs\test-reports\README.md
echo.
pause
exit /b 0
