# Optional, for MSI motherboards that also have MSI Center / Mystic Light installed.
#
# Registers a scheduled task that, at every sign-in, STOPS (never disables) the Mystic Light
# services and starts the OpenRGB service, so OpenRGB (and Beat Sync) get the RGB controller.
# Mystic Light stays installed: disabling or uninstalling it can make MSI Center remove the
# component and leave the RGB controller stuck dark until Mystic Light is reinstalled.
#
# Run from an elevated PowerShell:
#   powershell -ExecutionPolicy Bypass -File .\install-msi-mystic-light-takeover.ps1
# Remove:
#   powershell -ExecutionPolicy Bypass -File .\install-msi-mystic-light-takeover.ps1 -Uninstall

param([switch]$Uninstall)

$TaskName = "OpenRGB Takeover"
$Dir = Join-Path $env:ProgramData "OpenRGB-Takeover"

if (-not ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
        [Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw "Run this script from an elevated (Administrator) PowerShell."
}

if ($Uninstall) {
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
    Remove-Item $Dir -Recurse -Force -ErrorAction SilentlyContinue
    Write-Host "Removed '$TaskName'."
    return
}

if (-not (Get-Service OpenRGB -ErrorAction SilentlyContinue)) {
    Write-Warning "No 'OpenRGB' Windows service found. Install OpenRGB with its service option, or start OpenRGB with its SDK server enabled instead."
}

New-Item -ItemType Directory -Force $Dir | Out-Null
@'
$log = Join-Path $env:ProgramData "OpenRGB-Takeover\last-run.log"
"$(Get-Date) start" | Out-File $log
Start-Sleep -Seconds 20                      # let Mystic Light finish starting first
foreach ($s in 'Mystic_Light_Service','LightKeeperService') {
    for ($i = 0; $i -lt 10; $i++) {
        $svc = Get-Service $s -ErrorAction SilentlyContinue
        if (-not $svc) { "$s not found" | Out-File $log -Append; break }
        if ($svc.Status -eq 'Stopped') { "$s stopped" | Out-File $log -Append; break }
        try { Stop-Service $s -Force -ErrorAction Stop } catch { "$s stop retry: $($_.Exception.Message)" | Out-File $log -Append }
        Start-Sleep -Seconds 3
    }
}
Start-Sleep -Seconds 2
try { Start-Service OpenRGB -ErrorAction Stop; "OpenRGB started" | Out-File $log -Append } catch { "OpenRGB start failed: $($_.Exception.Message)" | Out-File $log -Append }
"$(Get-Date) done" | Out-File $log -Append
'@ | Set-Content (Join-Path $Dir "takeover.ps1") -Encoding UTF8

$action    = New-ScheduledTaskAction -Execute "powershell.exe" -Argument "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$Dir\takeover.ps1`""
$trigger   = New-ScheduledTaskTrigger -AtLogOn
$principal = New-ScheduledTaskPrincipal -UserId "SYSTEM" -LogonType ServiceAccount -RunLevel Highest
$settings  = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Minutes 5)
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Principal $principal -Settings $settings `
    -Description "Stops MSI Mystic Light and starts OpenRGB at sign-in" -Force | Out-Null
Write-Host "Installed '$TaskName'. It runs at every sign-in; log: $Dir\last-run.log"
