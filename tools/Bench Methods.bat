@echo off
rem Bench Methods.bat: races no parking, parking and rollout on fresh traffic until the window is closed.
rem An experiment (D75). Needs nothing installed but Python. Results: out\bench\summary.txt
setlocal
pushd "%~dp0.."
set "PYTHONUTF8=1"
set "EX3_RESULT=1"
if not exist "sim\__main__.py" goto not_extracted
call tools\find_python.bat
if not defined EX3_PY goto no_python
%EX3_PY% tools\bench_methods.py %*
set "EX3_RESULT=%errorlevel%"
goto done
:not_extracted
echo This file only works inside its folder. Extract the ZIP first, then double-click it again.
goto done
:no_python
echo This PC has no Python 3.10 or newer. Double-click Setup.bat once, then try again.
:done
popd
if not defined EX3_NO_PAUSE pause
exit /b %EX3_RESULT%
