@echo off
setlocal
cd /d %~dp0\..
echo [INFINITE] Gerando icone...
".\.venv\Scripts\python.exe" installer\make_icon.py
if errorlevel 1 exit /b 1
echo [INFINITE] Empacotando Infinite.exe e InfiniteCMD.exe...
if exist build rmdir /s /q build
if exist dist\Infinite rmdir /s /q dist\Infinite
rem python -m: o pyinstaller.exe do venv quebra quando a pasta do projeto muda de lugar
".\.venv\Scripts\python.exe" -m PyInstaller --noconfirm --clean Infinite.spec
if errorlevel 1 exit /b 1
echo.
echo [INFINITE] Executavel: dist\Infinite\Infinite.exe
echo [INFINITE] Console:    dist\Infinite\InfiniteCMD.exe
if not defined SKIP_PAUSE pause
endlocal
