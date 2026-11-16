@echo off
setlocal
cd /d %~dp0\..
call scripts\build_exe.bat
if errorlevel 1 exit /b 1
call scripts\make_installer.bat
if errorlevel 1 exit /b 1
echo.
echo [INFINITE] Pronto.
echo   dist\Infinite\Infinite.exe
echo   dist\installer\Infinite-Setup-v1.0.0.exe
if not defined SKIP_PAUSE pause
endlocal
