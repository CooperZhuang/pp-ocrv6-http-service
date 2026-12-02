param(
    [string]$ProjectDir = (Split-Path -Parent $PSScriptRoot),
    [switch]$Remove
)

$ErrorActionPreference = 'Stop'

$taskFull = 'PP-OCRv6\PP-OCRv6_HTTP'
$taskPath = '\PP-OCRv6\'
$taskName = 'PP-OCRv6_HTTP'

# Normalize "D:\Project\PP-OCRv6\bin\.." to the real project root.
$ProjectDir = [System.IO.Path]::GetFullPath($ProjectDir.TrimEnd('\'))

if ($Remove) {
    $task = Get-ScheduledTask -TaskPath $taskPath -TaskName $taskName -ErrorAction SilentlyContinue
    if ($task) {
        Unregister-ScheduledTask -InputObject $task -Confirm:$false
        Write-Host 'Removed.'
    } else {
        Write-Host 'Task not found.'
    }
    exit 0
}

if (-not (Test-Path (Join-Path $ProjectDir 'ocr_service.py'))) {
    Write-Host "ERROR: Cannot find ocr_service.py in $ProjectDir"
    exit 1
}

$launcher = Join-Path $ProjectDir 'bin\run_watchdog.vbs'
if (-not (Test-Path $launcher)) {
    Write-Host "ERROR: Cannot find run_watchdog.vbs in $ProjectDir\bin"
    exit 1
}

# wscript.exe "<launcher>" -- quoted so spaces in the project path survive.
$action = New-ScheduledTaskAction -Execute 'wscript.exe' -Argument "`"$launcher`"" -WorkingDirectory $ProjectDir

# Trigger: at user logon, then repeat every 5 minutes (so a crashed or
# manually-closed service comes back without a reboot).
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$repeat = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) `
    -RepetitionInterval (New-TimeSpan -Minutes 5) `
    -RepetitionDuration (New-TimeSpan -Days 3650)
$trigger.Repetition = $repeat.Repetition

$settings = New-ScheduledTaskSettingsSet `
    -ExecutionTimeLimit ([TimeSpan]::Zero) `
    -StartWhenAvailable `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -MultipleInstances IgnoreNew

Register-ScheduledTask -TaskName $taskFull -Action $action -Trigger $trigger `
    -Settings $settings -Force | Out-Null

Write-Host "Task $taskFull registered (logon + 5-min watchdog)."
exit 0
