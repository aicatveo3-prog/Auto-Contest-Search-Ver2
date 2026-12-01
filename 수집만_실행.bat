@echo off
chcp 65001 >nul
title 공모전 레이더 — DeepSeek V4.1 수동 수집
cd /d "%~dp0"

echo ==================================================
echo   7개 공공 포털 수집 + DeepSeek V4.1 분석을 시작합니다.
echo ==================================================
echo.

python run_collect.py --max-items 10 --batch-size 5 --deep-all

echo.
echo 완료되었습니다! 아무 키나 누르면 창이 닫힙니다.
pause >nul
