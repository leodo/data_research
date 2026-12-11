@echo off
chcp 65001 >nul
cd /d "%~dp0"
title 恐贪指数 · 本地站点

echo.
echo   ============================================
echo     恐贪指数 本地站点启动器
echo   ============================================
echo.

rem 清除继承的代理变量：暗盘行情/Hyperliquid 走直连，避免坏代理导致 SSL 握手失败
set "http_proxy="
set "https_proxy="
set "HTTP_PROXY="
set "HTTPS_PROXY="
set "PY=D:\ProgramData\anaconda3\python.exe"
if not exist "%PY%" set "PY=python"
rem 守护进程用 pythonw.exe 无窗口运行：桌面上只保留站点一个窗口
set "PYW=D:\ProgramData\anaconda3\pythonw.exe"
if not exist "%PYW%" set "PYW=%PY%"

netstat -ano | findstr "LISTENING" | findstr ":8040" >nul
if %errorlevel%==0 (
    echo   [提示] 8040 端口已在监听，站点可能已在运行。
    echo   直接打开 http://localhost:8040/index.html
    echo   如需重启，请先关闭"恐贪指数-Site"窗口。
    echo.
    pause
    exit /b 0
)

echo   [1/2] 启动站点（8040）...
start "恐贪指数-Site" "%PY%" start_site.py %*
echo   等待 8 秒，让站点绑定端口...
timeout /t 8 /nobreak >nul

echo   [2/2] 守护进程：默认不启用（关闭站点窗口即真正停止，不会被拉起）
rem 如需"站点崩溃自动拉起"，取消下一行注释（无窗口运行，日志 data\_runs\watchdog.log）：
rem start "" "%PYW%" tools\watchdog.py -- --no-browser

echo.
echo   完成。桌面上只会保留一个常驻窗口：
echo     恐贪指数-Site      关闭它即停止服务（无守护进程，不会再被拉起）
echo.
echo   访问 http://localhost:8040/index.html
echo   本窗口 5 秒后自动关闭（关掉不影响站点）。
timeout /t 5 /nobreak >nul
