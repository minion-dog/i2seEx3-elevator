@echo off
rem Setup.bat: prepares this folder for the tests and for the C allocator. Double-click it.
rem It downloads into this folder only: the test packages, Zig's C compiler if this PC has no
rem C compiler, and a private Python if this PC has no Python. Nothing is installed system-wide.
rem The demo does not need it: Run Demo.bat works without Setup. Linux twin: setup.sh
setlocal
pushd "%~dp0"
set "PYTHONUTF8=1"
set "EX3_RESULT=1"
if not exist "tools\setup_env.py" goto not_extracted
call tools\find_python.bat base
if not defined EX3_PY call tools\get_python.bat
if not defined EX3_PY goto no_python
%EX3_PY% tools\setup_env.py
set "EX3_RESULT=%errorlevel%"
goto done
:not_extracted
echo This file only works inside its folder. Extract the ZIP first:
echo right-click the ZIP file, choose "Extract All", then double-click Setup.bat in the new folder.
goto done
:no_python
echo Setup could not find Python and could not download it.
echo Install Python from the Microsoft Store (publisher: Python Software Foundation), then try again.
:done
popd
if not defined EX3_NO_PAUSE pause
exit /b %EX3_RESULT%
