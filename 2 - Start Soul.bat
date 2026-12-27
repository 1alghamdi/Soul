@echo off
setlocal
cd /d "%~dp0"
title Soul
set "SWARM="
if exist swarm_path.txt set /p SWARM=<swarm_path.txt
if defined SWARM if exist "%SWARM%\launch-windows.bat" goto found
for %%P in ("%~dp0engine\SwarmUI" "%~dp0..\SwarmUI" "%~dp0SwarmUI" "C:\SwarmUI" "D:\SwarmUI" "E:\SwarmUI" "%USERPROFILE%\SwarmUI" "%USERPROFILE%\Desktop\SwarmUI" "%USERPROFILE%\Documents\SwarmUI" "%USERPROFILE%\Downloads\SwarmUI") do (
  if exist "%%~fP\launch-windows.bat" (
    set "SWARM=%%~fP"
    goto found
  )
)
echo SwarmUI was not found.
echo If it is not installed yet, run "1 - Install Engine.bat" first.
echo If it is installed, paste the full path of its folder and press Enter.
set /p "SWARM=SwarmUI folder: "
set SWARM=%SWARM:"=%
if not exist "%SWARM%\launch-windows.bat" (
  echo There is no launch-windows.bat in that folder.
  pause
  exit /b 1
)
:found
>swarm_path.txt echo %SWARM%
echo SwarmUI: %SWARM%
set "PY=%SWARM%\dlbackend\comfy\python_embeded\python.exe"
if exist "%PY%" goto haspy
where py >nul 2>&1
if errorlevel 1 (
  echo.
  echo SwarmUI is not fully set up. Open it once, finish its install page
  echo with the ComfyUI option, then run this file again.
  pause
  exit /b 1
)
set "PY=py"
:haspy
rem Start SwarmUI only if nothing answers on its port.
"%PY%" -c "import socket;socket.create_connection(('127.0.0.1',7801),2)" >nul 2>&1
if errorlevel 1 start "SwarmUI" /min /d "%SWARM%" cmd /c launch-windows.bat --launch_mode none
"%PY%" server.py --open
pause
