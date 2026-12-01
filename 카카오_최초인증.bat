@echo off
chcp 65001 >nul
cd /d "%~dp0"
set PYTHONPATH=.
echo [공모전 레이더] 카카오톡 '나에게 보내기' 최초 1회 인증을 시작합니다...
python setup_kakao.py
pause
