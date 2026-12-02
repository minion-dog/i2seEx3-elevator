@echo off
rem Flash Board.bat: writes the ready program to the ESP32 board on the USB cable and checks it.
rem Double-click it with the board plugged in. It needs Setup.bat once. Wi-Fi is optional: put
rem the network name on line 1 and the password on line 2 of wifi.local.txt next to this file.
rem Linux twin: flash_board.sh
setlocal
pushd "%~dp0"
set "PYTHONUTF8=1"
set "EX3_RESULT=1"
if not exist "tools\flash_board.py" goto not_extracted
set "EX3_PY="
if exist ".python\ex3-setup-ok.txt" set EX3_PY=".python\tools\python.exe"
if exist ".venv\ex3-setup-ok.txt" set EX3_PY=".venv\Scripts\python.exe"
if not defined EX3_PY goto no_setup
%EX3_PY% tools\flash_board.py %*
set "EX3_RESULT=%errorlevel%"
goto done
:not_extracted
echo This file only works inside its folder. Extract the ZIP first:
echo right-click the ZIP file, choose "Extract All", then double-click Flash Board.bat in the new folder.
goto done
:no_setup
echo Writing to the board needs a one-time setup. Double-click Setup.bat first, then this file again.
set "EX3_RESULT=2"
:done
popd
if not defined EX3_NO_PAUSE pause
exit /b %EX3_RESULT%
