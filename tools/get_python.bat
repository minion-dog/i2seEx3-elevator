@echo off
rem get_python.bat: downloads a private copy of Python into the folder .python and sets EX3_PY to it.
rem No installer runs and no admin rights are needed. The file is python.org's own package from
rem nuget.org, one exact version, checked against its SHA-256 before it is unpacked.
set "EX3_PY="
set "EX3_URL=https://api.nuget.org/v3-flatcontainer/python/3.12.10/python.3.12.10.nupkg"
set "EX3_SHA=0eb85c2dfccccf1b17352de4c397f69194035b7d37149eacc16f1147d93de3b8"
echo Python was not found on this PC.
echo Downloading a private copy of Python, 15 MB, into the folder .python ...
if exist ".python" rmdir /s /q ".python"
mkdir ".python"
curl.exe -L --fail --silent --show-error --retry 2 --connect-timeout 15 -o ".python\python.zip" "%EX3_URL%"
if errorlevel 1 goto failed
certutil -hashfile ".python\python.zip" SHA256 | findstr /i "%EX3_SHA%" >nul
if errorlevel 1 goto failed
tar -xf ".python\python.zip" -C ".python" tools
if errorlevel 1 goto failed
del ".python\python.zip"
".python\tools\python.exe" -c "print(1)" >nul 2>&1
if errorlevel 1 goto failed
set EX3_PY=".python\tools\python.exe"
goto :eof
:failed
echo The download did not work. Check the internet connection.
if exist ".python" rmdir /s /q ".python"
