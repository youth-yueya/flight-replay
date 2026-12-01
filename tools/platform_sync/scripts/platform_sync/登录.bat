@echo off
chcp 65001 >nul
title BVR 平台登录
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0run.ps1" login
echo.
echo 按任意键关闭窗口...
pause >nul
