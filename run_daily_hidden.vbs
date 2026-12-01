' 공모전 레이더 매일 1회 자동 실행 런처 (콘솔 창 숨김 실행)
Option Explicit

Dim shell, fso, baseDir, cmd
Set shell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")

baseDir = fso.GetParentFolderName(WScript.ScriptFullName)
shell.CurrentDirectory = baseDir

' python.exe를 창 숨김(0) 모드로 실행 (콘솔 팝업 없음, 로그는 data/daily_logs/YYYY-MM-DD.log에 저장)
cmd = "cmd /c ""set PYTHONPATH=. && python daily_runner.py"""
shell.Run cmd, 0, False
