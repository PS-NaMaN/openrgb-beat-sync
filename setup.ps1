# OpenRGB Beat Sync - one-time setup
# Creates a local Python environment, installs dependencies and adds a desktop shortcut.
# Usage (PowerShell, in this folder):  powershell -ExecutionPolicy Bypass -File .\setup.ps1

$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path

$py = (Get-Command python -ErrorAction SilentlyContinue).Source
if (-not $py) { throw "Python 3.10+ not found. Install it from https://www.python.org/downloads/ (tick 'Add to PATH')." }

Write-Host "Creating virtual environment..."
& $py -m venv "$here\.venv"
& "$here\.venv\Scripts\python.exe" -m pip install --upgrade pip | Out-Null
Write-Host "Installing dependencies..."
& "$here\.venv\Scripts\python.exe" -m pip install -r "$here\requirements.txt"

Write-Host "Creating desktop shortcut..."
$lnk = (New-Object -ComObject WScript.Shell).CreateShortcut("$([Environment]::GetFolderPath('Desktop'))\Beat Sync.lnk")
# Target the base interpreter directly: the venv's pythonw.exe is only a launcher (an extra process).
# beat_sync_ui.pyw adds the venv's packages itself.
$basePyw = & "$here\.venv\Scripts\python.exe" -c "import os,sys;print(os.path.join(sys.base_prefix,'pythonw.exe'))"
$lnk.TargetPath = $basePyw
$lnk.Arguments = "`"$here\beat_sync_ui.pyw`""
$lnk.WorkingDirectory = $here
$lnk.Description = "OpenRGB Beat Sync"
& "$here\.venv\Scripts\python.exe" "$here\make_icon.py" | Out-Null
if (Test-Path "$here\icon.ico") { $lnk.IconLocation = "$here\icon.ico" }
$lnk.Save()

Write-Host "Done. Start 'Beat Sync' from your desktop."
