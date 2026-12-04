@echo off
rem Flash Board Bluetooth.bat: writes the program with Bluetooth instead of Wi-Fi to a classic ESP32 (D77).
rem Double-click it with the board plugged in. It needs Setup.bat once. Then pair "Ex3-Elevator" in
rem the Windows Bluetooth settings: it gets a COM port that the page opens like the cable.
setlocal
pushd "%~dp0.."
set "PYTHONUTF8=1"
set "EX3_RESULT=1"
if not exist "tools\flash_board.py" goto not_extracted
set "EX3_PY="
if exist ".python\ex3-setup-ok.txt" set EX3_PY=".python\tools\python.exe"
if exist ".venv\ex3-setup-ok.txt" set EX3_PY=".venv\Scripts\python.exe"
if not defined EX3_PY goto no_setup
%EX3_PY% tools\flash_board.py --bluetooth %*
set "EX3_RESULT=%errorlevel%"
goto done
:not_extracted
echo This file only works inside its folder. Extract the ZIP first:
echo right-click the ZIP file, choose "Extract All", then double-click tools\Flash Board Bluetooth.bat in the new folder.
goto done
:no_setup
echo Writing to the board needs a one-time setup. Double-click Setup.bat first, then this file again.
set "EX3_RESULT=2"
:done
popd
if not defined EX3_NO_PAUSE pause
exit /b %EX3_RESULT%
