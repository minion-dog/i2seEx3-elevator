@echo off
rem find_python.bat: sets EX3_PY to a command that runs Python 3.10 or newer, or leaves it empty.
rem Called by the starters from the project folder. With the word "base" it skips the .venv folder.
rem A Python counts only if it really runs a one-line program: the Windows Store alias does not.
set "EX3_PY="
set "EX3_TEST=import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)"
if not exist ".python\tools\python.exe" goto try_venv
".python\tools\python.exe" -c "%EX3_TEST%" >nul 2>&1
if not errorlevel 1 set EX3_PY=".python\tools\python.exe"
if defined EX3_PY goto :eof
:try_venv
if defined EX3_FORCE_PRIVATE_PYTHON goto :eof
if "%~1"=="base" goto try_system
if not exist ".venv\Scripts\python.exe" goto try_system
".venv\Scripts\python.exe" -c "%EX3_TEST%" >nul 2>&1
if not errorlevel 1 set EX3_PY=".venv\Scripts\python.exe"
if defined EX3_PY goto :eof
:try_system
py -3 -c "%EX3_TEST%" >nul 2>&1
if not errorlevel 1 set EX3_PY=py -3
if defined EX3_PY goto :eof
python -c "%EX3_TEST%" >nul 2>&1
if not errorlevel 1 set EX3_PY=python
if defined EX3_PY goto :eof
python3 -c "%EX3_TEST%" >nul 2>&1
if not errorlevel 1 set EX3_PY=python3
