param(
    [string]$RunTime = "08:00",
    [string]$TaskName = "ContestRadarDaily",
    [switch]$Unregister
)

$ErrorActionPreference = "Stop"
$ProjectDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$VbsPath = Join-Path $ProjectDir "run_daily_hidden.vbs"

if ($Unregister) {
    if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) {
        Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
        Write-Host "[완료] 작업 스케줄러에서 '$TaskName'을 삭제했습니다." -ForegroundColor Yellow
    } else {
        Write-Host "[안내] 등록된 '$TaskName' 작업이 없습니다." -ForegroundColor Gray
    }
    exit 0
}

if (-not (Test-Path $VbsPath)) {
    throw "런처 파일을 찾을 수 없습니다: $VbsPath"
}

# 콘솔 창 없이 숨김 실행하는 wscript.exe 액션
$Action = New-ScheduledTaskAction -Execute "wscript.exe" -Argument "`"$VbsPath`"" -WorkingDirectory $ProjectDir

# 트리거 1: 매일 오전 지정 시각(기본 08:00)
$TriggerDaily = New-ScheduledTaskTrigger -Daily -At $RunTime
# 트리거 2: 현재 사용자 Windows 로그인 시 (오전 8시에 PC가 꺼져 있었어도 로그인하면 자동 실행; state.json이 하루 1회만 가드)
$TriggerLogon = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME

$Settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -StartWhenAvailable `
    -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Hours 2)

$Principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited

Register-ScheduledTask `
    -TaskName $TaskName `
    -Action $Action `
    -Trigger @($TriggerDaily, $TriggerLogon) `
    -Settings $Settings `
    -Principal $Principal `
    -Description "공모전 레이더 매일 1회 자동 수집, DeepSeek V4.1 심층분석, docs/ 배포 및 카카오톡 알림" `
    -Force | Out-Null

Write-Host "============================================================" -ForegroundColor Cyan
Write-Host "[등록 완료] Windows 작업 스케줄러: $TaskName" -ForegroundColor Green
Write-Host " - 실행 시각 : 매일 $RunTime + PC 로그인 시 (하루 1회 가드 적용)"
Write-Host " - 숨김 런처 : $VbsPath"
Write-Host " - 로그 위치 : $ProjectDir\data\daily_logs\"
Write-Host " - 삭제 방법 : .\register_daily_task.ps1 -Unregister"
Write-Host "============================================================" -ForegroundColor Cyan
