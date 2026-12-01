@echo off
chcp 65001 >nul
cd /d "%~dp0"

echo.
echo   正在打包 MCLite 为独立 exe...
echo.

python -m PyInstaller --noconfirm --clean --onefile --windowed ^
  --name "MCLite" ^
  --icon "app.ico" ^
  --add-data "web;web" ^
  desktop.py

echo.
if exist "dist\MCLite.exe" (
    echo   打包完成: dist\MCLite.exe
) else (
    echo   打包失败，请查看上方错误信息
)
pause
