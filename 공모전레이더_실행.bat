@echo off
chcp 65001 >nul
title 공모전 레이더 (DeepSeek V4.1 자동 탐색기)
cd /d "%~dp0"

echo ==================================================
echo   공모전 레이더 서버를 시작합니다...
echo   주소: http://127.0.0.1:8000
echo   종료하려면 이 창을 닫거나 Ctrl+C를 누르세요.
echo ==================================================
echo.

:: 이미 8000 포트가 열려 있으면 브라우저만 바로 엽니다
netstat -ano | findstr ":8000 " | findstr "LISTENING" >nul
if %errorlevel%==0 (
    echo [안내] 서버가 이미 실행 중입니다. 브라우저를 엽니다...
    start "" "http://127.0.0.1:8000"
    timeout /t 2 >nul
    exit /b 0
)

:: 2초 뒤 기본 브라우저 자동 열기
start "" cmd /c "timeout /t 2 /nobreak >nul && start http://127.0.0.1:8000"

python -m uvicorn backend.app:app --host 127.0.0.1 --port 8000
pause
