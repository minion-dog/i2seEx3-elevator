@echo off
rem Run Demo.bat: runs the elevator simulation with the allocator and shows the result. Double-click it.
rem It installs nothing and downloads nothing. If this PC has no Python, or the run fails,
rem it shows the recorded demo page instead. Linux twin: run_demo.sh
setlocal
pushd "%~dp0"
set "PYTHONUTF8=1"
set "EX3_RESULT=1"
if not exist "sim\__main__.py" goto not_extracted
set "EX3_ARGS="
if defined EX3_NO_BROWSER set "EX3_ARGS=--no-browser"
call tools\find_python.bat
if not defined EX3_PY goto no_python
%EX3_PY% -m sim demo %EX3_ARGS% %*
set "EX3_RESULT=%errorlevel%"
if "%EX3_RESULT%"=="0" goto done
echo The live run did not work (exit %EX3_RESULT%). Opening a recorded run made on the build machine instead. Details: out\run-log.txt
goto recorded
:not_extracted
echo This file only works inside its folder. Extract the ZIP first:
echo right-click the ZIP file, choose "Extract All", then double-click Run Demo.bat in the new folder.
goto done
:no_python
echo This PC has no Python 3.10 or newer: opening a recorded run instead. To run it here, double-click Setup.bat once, then Run Demo.bat again.
:recorded
if not exist "docs\demo\index.html" goto done
set "EX3_RESULT=0"
echo Recorded page: docs\demo\index.html
if not defined EX3_NO_BROWSER start "" "docs\demo\index.html"
:done
popd
if not defined EX3_NO_PAUSE pause
exit /b %EX3_RESULT%
