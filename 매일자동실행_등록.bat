@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo [공모전 레이더] Windows 작업 스케줄러에 매일 오전 08:00 자동 실행을 등록합니다...
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0register_daily_task.ps1" -RunTime "08:00"
pause
