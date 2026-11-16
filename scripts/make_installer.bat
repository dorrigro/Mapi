@echo off
setlocal
cd /d %~dp0\..
if not exist "dist\Infinite\Infinite.exe" (
  echo [ERRO] Rode primeiro: scripts\build_exe.bat
  if not defined SKIP_PAUSE pause
  exit /b 1
)
if not exist "dist\installer" mkdir dist\installer
set "ISCC="
if exist "C:\Program Files\Inno Setup 7\ISCC.exe" set "ISCC=C:\Program Files\Inno Setup 7\ISCC.exe"
if not defined ISCC if exist "C:\Program Files (x86)\Inno Setup 7\ISCC.exe" set "ISCC=C:\Program Files (x86)\Inno Setup 7\ISCC.exe"
if not defined ISCC if exist "C:\Program Files\Inno Setup 6\ISCC.exe" set "ISCC=C:\Program Files\Inno Setup 6\ISCC.exe"
if not defined ISCC if exist "C:\Program Files (x86)\Inno Setup 6\ISCC.exe" set "ISCC=C:\Program Files (x86)\Inno Setup 6\ISCC.exe"
if not defined ISCC (
  echo [ERRO] Inno Setup nao encontrado.
  if not defined SKIP_PAUSE pause
  exit /b 1
)
echo [INFINITE] Compilando instalador com:
echo   %ISCC%
"%ISCC%" installer\Infinite.iss
if errorlevel 1 exit /b 1
echo.
echo [INFINITE] Instalador: dist\installer\Infinite-Setup-v1.0.0.exe
if not defined SKIP_PAUSE pause
endlocal
