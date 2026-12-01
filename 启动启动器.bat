@echo off
chcp 65001 >nul
cd /d "%~dp0"

echo.
echo   MCLite 启动器
echo   ---------------------------------------
echo   正在启动桌面应用...

if exist "MCLite.exe" (
    start "" "MCLite.exe"
) else (
    echo   [错误] 未找到 MCLite.exe
    echo   请先运行「打包成exe.bat」生成主程序。
    pause
)
