@echo off
cd /d "%~dp0"
echo This installs SwarmUI (the image engine) into the engine folder.
echo It uses the official SwarmUI installer. Windows may ask you to allow .NET and Git.
echo.
echo A page opens in your browser when it is ready. On that page:
echo   - Backend: choose ComfyUI (Local)
echo   - Models: choose none. Soul downloads the right one for you.
echo.
pause
call "engine\install-windows.bat"
