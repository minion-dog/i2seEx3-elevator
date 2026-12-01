@echo off
rem Setup.bat: prepares this computer for the project. Double-click it.
rem
rem What it installs. Everything goes into the folder .venv inside this project.
rem Nothing is installed system-wide and no admin rights are needed.
rem   1. The Python packages of requirements-dev.txt: jsonschema, pytest, ruff, mypy, types-jsonschema.
rem   2. Only if no C compiler is found on this computer: the pip package "ziglang",
rem      which is Zig's C compiler, about 100 MB to download.
rem Then it runs tools\tool_check.py, which writes setup-report.txt,
rem and it writes the exact package versions to requirements.lock.txt.
setlocal
cd /d "%~dp0"
rem Python reads and prints text as UTF-8, so Hebrew file content never breaks a tool.
set "PYTHONUTF8=1"
echo === I2SE Ex3: setup ===
echo.

set "PY="
py -3 --version >nul 2>&1
if not errorlevel 1 set "PY=py -3"
if defined PY goto have_python
python --version >nul 2>&1
if not errorlevel 1 set "PY=python"
if defined PY goto have_python

echo Python was not found on this computer.
echo.
echo How to install it:
echo   1. Open the Microsoft Store.
echo   2. Search for "Python" (publisher: Python Software Foundation) and press Get.
echo   3. When it finishes, double-click Setup.bat again.
echo.
if not defined EX3_NO_PAUSE pause
exit /b 1

:have_python
echo Step 1 of 3: making a private Python environment in the folder .venv ...
if exist ".venv\Scripts\python.exe" goto have_venv
%PY% -m venv .venv
if errorlevel 1 goto failed
:have_venv
set "VPY=.venv\Scripts\python.exe"

echo Step 2 of 3: installing the packages. This can take a few minutes ...
"%VPY%" -m pip install --quiet --upgrade pip
"%VPY%" -m pip install --quiet -r requirements-dev.txt
if errorlevel 1 goto failed

echo Step 3 of 3: checking the tools ...
echo.
"%VPY%" tools\tool_check.py
if errorlevel 2 goto need_compiler
if errorlevel 1 goto check_failed
goto finished

:need_compiler
echo.
echo No C compiler was found. Downloading Zig's C compiler, about 100 MB. This can take a few minutes ...
"%VPY%" -m pip install --quiet ziglang
if errorlevel 1 goto failed
echo.
"%VPY%" tools\tool_check.py
if errorlevel 1 goto check_failed

:finished
"%VPY%" -m pip freeze > requirements.lock.txt
echo.
echo Setup finished: everything works.
echo The details are in the file setup-report.txt
echo.
if not defined EX3_NO_PAUSE pause
exit /b 0

:check_failed
echo.
echo Setup finished, but the tool check found a problem.
echo What it found is in the file setup-report.txt
echo.
if not defined EX3_NO_PAUSE pause
exit /b 1

:failed
echo.
echo Setup stopped: a step failed. The lines above say which one.
echo Check the internet connection and double-click Setup.bat again.
echo.
if not defined EX3_NO_PAUSE pause
exit /b 1
