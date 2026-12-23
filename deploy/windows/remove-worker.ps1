# Stops Plank's worker and no longer starts it at sign-in. The sign-in, the workspace and the logs stay in data\host.
#   powershell -ExecutionPolicy Bypass -File deploy\windows\remove-worker.ps1

param([string]$TaskName = 'Plank worker')
$ErrorActionPreference = 'Stop'

if (-not (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue)) {
    Write-Host "There is no task named '$TaskName'."
    exit 0
}
Stop-ScheduledTask -TaskName $TaskName
Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
Write-Host 'The worker is removed. If it was reading a design, end the Inventor without a window in Task Manager.'
