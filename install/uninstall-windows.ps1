# Removes the Plank program that is in the same folder as this script. The installer puts it there as uninstall.ps1.
# Settings, sign-ins, logs and CAD stay, and it says where they are.

param([string]$ShortcutFolder, [string]$TaskName = 'Plank worker', [switch]$Pause)
$ErrorActionPreference = 'Stop'
$folder = $PSScriptRoot
if (-not $ShortcutFolder) { $ShortcutFolder = [Environment]::GetFolderPath('Programs') }

try {
    $marker = Join-Path $folder 'installed-by-plank.txt'
    if (-not (Test-Path $marker)) { throw "$folder was not made by Plank's installer, so nothing was removed." }
    $program = ((Get-Content $marker -TotalCount 1) -split '[ .]')[2]

    if ($program -eq 'worker') {
        $task = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
        if ($task -and $task.Actions[0].WorkingDirectory -eq $folder) {
            Stop-ScheduledTask -TaskName $TaskName
            Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
            Start-Sleep -Seconds 2
        }
    }
    if (Get-Process | Where-Object { $_.Path -and $_.Path.StartsWith("$folder\", 'OrdinalIgnoreCase') }) {
        throw 'Plank is running. Close it, then start this again.'
    }

    # Only what the installer made, by name
    foreach ($name in '.venv', 'python', 'bin', 'config\host.yaml', 'installed-by-plank.txt', 'uninstall.ps1') {
        $path = Join-Path $folder $name
        if (Test-Path $path) { Remove-Item -Recurse -Force $path }
    }
    $links = @{ designer = 'Plank', 'Plank command line'; simulation = @('Plank simulation'); worker = @() }[$program]
    foreach ($name in @($links) + "Uninstall Plank $program") {
        $link = Join-Path $ShortcutFolder "$name.lnk"
        if (Test-Path $link) { Remove-Item $link }
    }
    foreach ($path in (Join-Path $folder 'config'), $folder) {
        if ((Test-Path $path) -and -not (Get-ChildItem -Force $path)) { Remove-Item $path }
    }

    Write-Host "The Plank $program is removed."
    if ($program -eq 'designer') { Write-Host "Your sign-in and logs stay in $env:LOCALAPPDATA\Plank, and your CAD where it was." }
    if (Test-Path $folder) { Write-Host "These stay, the server's token included. Delete the folder if you do not need them: $folder" }
}
catch { Write-Host "Not removed. $_" -ForegroundColor Red; $failed = $true }
if ($Pause) { Read-Host 'Press Enter to close' | Out-Null }
if ($failed) { exit 1 }
