@echo off
rem Run Tests.bat: runs every test and check and writes the test report. Double-click it.
rem The report is saved in docs\test-reports\README.md. Linux twin: run_tests.sh
setlocal
pushd "%~dp0"
set "PYTHONUTF8=1"
set "EX3_RESULT=1"
if not exist "tools\test_report.py" goto not_extracted
set "EX3_PY="
if exist ".python\ex3-setup-ok.txt" set EX3_PY=".python\tools\python.exe"
if exist ".venv\ex3-setup-ok.txt" set EX3_PY=".venv\Scripts\python.exe"
if not defined EX3_PY goto no_setup
%EX3_PY% tools\test_report.py %*
set "EX3_RESULT=%errorlevel%"
goto done
:not_extracted
echo This file only works inside its folder. Extract the ZIP first:
echo right-click the ZIP file, choose "Extract All", then double-click Run Tests.bat in the new folder.
goto done
:no_setup
echo The tests need a one-time setup. Double-click Setup.bat first, then this file again.
:done
popd
if not defined EX3_NO_PAUSE pause
exit /b %EX3_RESULT%
