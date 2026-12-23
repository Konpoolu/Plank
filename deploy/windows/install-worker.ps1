# Starts Plank's worker by itself whenever you sign in to Windows on this PC.
# install\windows.ps1 runs it. In a copy of the repository with a .venv, run it yourself as the Windows user that has
# Inventor, after python -m plank.host sign-in:
#   powershell -ExecutionPolicy Bypass -File deploy\windows\install-worker.ps1
#
# It is a task and not a Windows service, because Inventor needs a signed-in desktop.

param([string]$TaskName = 'Plank worker', [string]$PlankFolder)
$ErrorActionPreference = 'Stop'

if (-not $PlankFolder) { $PlankFolder = Join-Path $PSScriptRoot '..\..' }
$plank = (Resolve-Path $PlankFolder).Path
# pythonw is Python without a window, which somebody could close by accident. The log is in data\host\logs
$python = Join-Path $plank '.venv\Scripts\pythonw.exe'
if (-not (Test-Path $python)) {
    throw "There is no $python. Make the virtual environment first: see Commands in CLAUDE.md."
}

$user = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$action = New-ScheduledTaskAction -Execute $python -Argument '-m plank.host run' -WorkingDirectory $plank
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $user
# Windows' own "restart on failure" reacts only when a program cannot be started, not when it stops later.
# So the task is started again every 5 minutes, and Windows ignores that while the worker runs. This needs a trigger of
# its own: a repetition of the sign-in trigger begins only at the next sign-in, and never after a start by hand.
$every5 = New-ScheduledTaskTrigger -Once -At (Get-Date) -RepetitionInterval (New-TimeSpan -Minutes 5)
$settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit ([TimeSpan]::Zero) `
    -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
# Only while this user is signed in, and without administrator rights
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited

Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger, $every5 -Settings $settings `
    -Principal $principal -Description 'Reads pushed CAD with Inventor for the Plank server' -Force | Out-Null
Write-Host "The worker starts within 5 minutes, and whenever you sign in. To start it now: Start-ScheduledTask '$TaskName'"
