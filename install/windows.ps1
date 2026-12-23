# Installs one of Plank's programs for the Windows user who runs it. No administrator rights are needed.
# The .cmd files beside this one start it, so that a double click is enough. To update: run it again with the new files.
#   powershell -ExecutionPolicy Bypass -File install\windows.ps1 designer      (or worker, or simulation)
#
# Everything goes into one folder, with a Python of its own: no other Python on the PC is used or changed.

param(
    [Parameter(Mandatory)][ValidateSet('designer', 'worker', 'simulation')][string]$Program,
    [string]$Folder,                            # where to install, instead of the usual folder
    [string]$ShortcutFolder,                    # instead of the Start menu
    [string]$TaskName = 'Plank worker',
    [switch]$NoSignIn                           # worker: only install, do not sign in or start it
)
$ErrorActionPreference = 'Stop'
trap { Write-Host "`nStopped. $_" -ForegroundColor Red; exit 1 }
$ProgressPreference = 'SilentlyContinue'        # Windows PowerShell downloads many times slower while it draws progress
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

# uv fetches Python and Plank's libraries. To use a newer one, change both lines (github.com/astral-sh/uv/releases)
$UvVersion = '0.14.0'
$UvHash = '4599e5fcab7f4eb1c1524c2ead0a95f825971b5d32015cdc22477193b4b7e27f'

$about = @{
    designer   = @{ Extra = 'client'; Folder = "$env:LOCALAPPDATA\Programs\Plank"; Check = 'import plank.client.cli, plank.client.window.main' }
    # A short path: Windows refuses paths over 259 characters, and the designs are copied below this folder
    worker     = @{ Extra = 'host'; Folder = "$env:LOCALAPPDATA\PlankWorker"; Check = 'import plank.host.__main__, win32com.client' }
    simulation = @{ Extra = 'sim'; Folder = "$env:LOCALAPPDATA\Programs\PlankSimulation"; Check = 'import plank.sim.__main__, mujoco' }
}[$Program]
if (-not $Folder) { $Folder = $about.Folder }
$Folder = [IO.Path]::GetFullPath($Folder).TrimEnd('\')
if (-not $ShortcutFolder) { $ShortcutFolder = [Environment]::GetFolderPath('Programs') }
$source = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$python = Join-Path $Folder '.venv\Scripts\python.exe'
$marker = Join-Path $Folder 'installed-by-plank.txt'

function Invoke-Program([string]$File, [string[]]$Arguments) {
    & $File @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$(Split-Path -Leaf $File) $($Arguments[0]) failed. The reason is above. Is this PC online?" }
}

function New-Shortcut([string]$Name, [string]$Target, [string]$Arguments, [string]$About) {
    $link = (New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $ShortcutFolder "$Name.lnk"))
    $link.TargetPath = $Target
    $link.Arguments = $Arguments
    $link.WorkingDirectory = $env:USERPROFILE
    $link.Description = $About
    $link.Save()
}

# --- Is it safe to install here? ---
if (-not (Test-Path (Join-Path $source 'pyproject.toml'))) { throw 'Run this from the whole Plank folder: extract the ZIP file first.' }
if ((Test-Path $Folder) -and -not (Test-Path $marker) -and (Get-ChildItem -Force $Folder)) {
    throw "$Folder already holds something else, so nothing was installed. Give another folder with -Folder."
}
if ($Program -eq 'worker') {
    $task = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    if ($task -and $task.Actions[0].WorkingDirectory -ne $Folder) {
        throw "A worker already runs from $($task.Actions[0].WorkingDirectory). Remove it first with deploy\windows\remove-worker.ps1 there."
    }
    if ($task) { Stop-ScheduledTask -TaskName $TaskName; Start-Sleep -Seconds 2 }
}
if (Get-Process | Where-Object { $_.Path -and $_.Path.StartsWith("$Folder\", 'OrdinalIgnoreCase') }) {
    throw 'Plank is running. Close it, then start this again.'
}

# --- Python, Plank and its libraries ---
Write-Host "Installing the Plank $Program in $Folder"
New-Item -ItemType Directory -Force $Folder, $ShortcutFolder | Out-Null
Set-Content $marker "The Plank $Program. Remove it with uninstall.ps1 in this folder." -Encoding Ascii
$temporary = Join-Path ([IO.Path]::GetTempPath()) "plank-install-$([guid]::NewGuid().ToString('N'))"
New-Item -ItemType Directory $temporary | Out-Null
try {
    $zip = Join-Path $temporary 'uv.zip'
    Invoke-WebRequest -UseBasicParsing -OutFile $zip `
        "https://github.com/astral-sh/uv/releases/download/$UvVersion/uv-x86_64-pc-windows-msvc.zip"
    if ((Get-FileHash $zip -Algorithm SHA256).Hash -ne $UvHash) { throw 'The download of uv is damaged or was changed. Nothing was run.' }
    Expand-Archive $zip (Join-Path $temporary 'uv')
    $uv = Join-Path $temporary 'uv\uv.exe'

    $env:UV_CACHE_DIR = Join-Path $temporary 'cache'
    $env:UV_PYTHON_INSTALL_DIR = Join-Path $Folder 'python'
    $env:UV_PYTHON_INSTALL_REGISTRY = '0'       # do not offer this Python to other programs
    $env:UV_NO_CONFIG = '1'
    $env:UV_LINK_MODE = 'copy'
    Invoke-Program $uv @('venv', '--quiet', '--allow-existing', '--managed-python', '--python', '3.13', (Join-Path $Folder '.venv'))
    $address = ([Uri]$source).AbsoluteUri       # an address also works for a folder with spaces in its name
    Invoke-Program $uv @('pip', 'install', '--python', $python, '--reinstall-package', 'plank', "plank[$($about.Extra)] @ $address")
}
finally {
    Remove-Item -Recurse -Force $temporary -ErrorAction SilentlyContinue
    Remove-Item Env:UV_CACHE_DIR, Env:UV_PYTHON_INSTALL_DIR, Env:UV_PYTHON_INSTALL_REGISTRY, Env:UV_NO_CONFIG, Env:UV_LINK_MODE -ErrorAction SilentlyContinue
}
Push-Location $Folder
try { Invoke-Program $python @('-c', $about.Check) } finally { Pop-Location }

# --- Shortcuts, and what each program needs of its own ---
$uninstall = Join-Path $Folder 'uninstall.ps1'
Copy-Item (Join-Path $PSScriptRoot 'uninstall-windows.ps1') $uninstall
$details = "-NoProfile -ExecutionPolicy Bypass -File `"$uninstall`" -ShortcutFolder `"$ShortcutFolder`" -TaskName `"$TaskName`" -Pause"
New-Shortcut "Uninstall Plank $Program" "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe" $details "Removes the Plank $Program from this PC"

$bin = Join-Path $Folder 'bin'                  # only Plank's own commands, so that no other python is hidden
New-Item -ItemType Directory -Force $bin | Out-Null
$commandLine = "/k `"set `"PATH=$bin;%PATH%`"`""
if ($Program -eq 'designer') {
    Set-Content (Join-Path $bin 'plank.cmd') '@"%~dp0..\.venv\Scripts\plank.exe" %*' -Encoding Ascii
    New-Shortcut 'Plank' (Join-Path $Folder '.venv\Scripts\plank-window.exe') '' 'Push and pull CAD'
    New-Shortcut 'Plank command line' "$env:SystemRoot\System32\cmd.exe" $commandLine 'Type: plank --help'
    Write-Host "`nDone. Open Plank from the Start menu. It asks for the server's address and a token (docs\file-manager.md)."
}
elseif ($Program -eq 'simulation') {
    Set-Content (Join-Path $bin 'plank-sim.cmd') '@"%~dp0..\.venv\Scripts\python.exe" -m plank.sim %*' -Encoding Ascii
    New-Shortcut 'Plank simulation' "$env:SystemRoot\System32\cmd.exe" $commandLine 'Type: plank-sim run --help'
    Write-Host "`nDone. Open 'Plank simulation' from the Start menu and type: plank-sim run --help (docs\simulation.md)"
}
else {
    New-Item -ItemType Directory -Force (Join-Path $Folder 'config') | Out-Null
    Copy-Item (Join-Path $source 'config\host.yaml') (Join-Path $Folder 'config\host.yaml')     # your own go in host.local.yaml
    if (-not (Test-Path 'Registry::HKEY_CLASSES_ROOT\Inventor.Application')) {
        Write-Warning 'Autodesk Inventor was not found on this PC. The worker cannot read designs without it.'
    }
    if ($NoSignIn) { Write-Host "`nInstalled, but not signed in and not started."; return }
    if (-not (Test-Path (Join-Path $Folder 'data\host\sign-in.json'))) {
        Write-Host "`nMake a token on the server with: sudo plank-server create-host `"$env:COMPUTERNAME`""
        Push-Location $Folder
        try { & $python -m plank.host sign-in } finally { Pop-Location }
        if ($LASTEXITCODE -ne 0) { throw 'Installed, but not signed in. Start this again to try once more.' }
    }
    & (Join-Path $source 'deploy\windows\install-worker.ps1') -TaskName $TaskName -PlankFolder $Folder
    Start-ScheduledTask -TaskName $TaskName
    Write-Host "`nDone. The worker runs. The server's first page shows this PC as connected (docs\host-setup.md)."
}
