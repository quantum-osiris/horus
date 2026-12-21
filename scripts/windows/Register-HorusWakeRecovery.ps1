# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0
<#
.SYNOPSIS
  Installs `Invoke-HorusWakeRecovery.ps1` and registers the event-driven HORUS Scheduled Task.

.DESCRIPTION
  - Elevated mode (Administrator): copies script to `C:\ProgramData\Horus\Invoke-HorusWakeRecovery.ps1`,
    registers `HORUS-NodeBeta-WakeRecovery` with HighestAvailable privileges bound to:
      * Microsoft-Windows-Kernel-Power EventID 107 (S3/S4 Resume) & 507 (Modern Standby S0ix Exit)
      * Microsoft-Windows-Power-Troubleshooter EventID 1 (Wake Source Logged)
      * User Logon
    configures the Private LocalSubnet firewall rule + `0.0.0.0:8776 -> 127.0.0.1:8777` TLS portproxy,
    and executes a live dry-run immediately.
  - Non-elevated `-UserOnly` mode: installs to `%LOCALAPPDATA%\Horus\Invoke-HorusWakeRecovery.ps1` and
    registers a LeastPrivilege wake/logon task that wakes WSL2 Ubuntu-D, starts HORUS systemd units,
    and starts Windows `adb.exe` for automatic USB plug-in `adb reverse` without requiring UAC.
#>
[CmdletBinding()]
param(
    [switch]$UserOnly,
    [switch]$SelfElevate,
    [switch]$SwitchPreferredSsidToPrivate,
    [string]$PreferredSsid = "Osiris"
)

$ErrorActionPreference = "Stop"

$IsAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator
)

if (-not $IsAdmin -and -not $UserOnly) {
    if ($SelfElevate) {
        $argList = @(
            "-NoProfile",
            "-ExecutionPolicy", "Bypass",
            "-File", "`"$PSCommandPath`"",
            "-PreferredSsid", "`"$PreferredSsid`""
        )
        if ($SwitchPreferredSsidToPrivate) { $argList += "-SwitchPreferredSsidToPrivate" }
        Start-Process -FilePath "powershell.exe" -Verb RunAs -ArgumentList $argList -Wait
        exit $LASTEXITCODE
    }
    throw "Run in an Elevated PowerShell window (Administrator), pass -SelfElevate for a UAC prompt, or pass -UserOnly for non-admin USB/WSL wake recovery."
}

$SourceScript = Join-Path $PSScriptRoot "Invoke-HorusWakeRecovery.ps1"
if (-not (Test-Path $SourceScript)) {
    throw "Missing companion script: $SourceScript"
}

$TargetDir = if ($IsAdmin -and -not $UserOnly) { "C:\ProgramData\Horus" } else { Join-Path $env:LOCALAPPDATA "Horus" }
New-Item -ItemType Directory -Path $TargetDir -Force | Out-Null
$InstalledScript = Join-Path $TargetDir "Invoke-HorusWakeRecovery.ps1"
Copy-Item -Path $SourceScript -Destination $InstalledScript -Force

$TaskName = if ($IsAdmin -and -not $UserOnly) { "HORUS-NodeBeta-WakeRecovery" } else { "HORUS-NodeBeta-UserWakeRecovery" }
$RunLevel = if ($IsAdmin -and -not $UserOnly) { "HighestAvailable" } else { "LeastPrivilege" }
$CurrentUserSid = [System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value

$ExtraFlags = @()
if ($UserOnly -or -not $IsAdmin) { $ExtraFlags += "-UserScopeOnly" }
if ($SwitchPreferredSsidToPrivate) { $ExtraFlags += "-SwitchPreferredSsidToPrivate -PreferredSsid `"$PreferredSsid`"" }
$ExtraFlagStr = ($ExtraFlags -join " ").Trim()

$TaskXml = @"
<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.4" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>Wakes WSL2 Ubuntu-D, ensures HORUS systemd units, refreshes 8776->8777 TLS portproxy, and starts Windows adb.exe for Fold 8 USB reverse tunnels.</Description>
  </RegistrationInfo>
  <Triggers>
    <LogonTrigger>
      <Enabled>true</Enabled>
      <UserId>$CurrentUserSid</UserId>
    </LogonTrigger>
    <EventTrigger>
      <Enabled>true</Enabled>
      <Subscription>&lt;QueryList&gt;&lt;Query Id="0" Path="System"&gt;&lt;Select Path="System"&gt;*[System[Provider[@Name='Microsoft-Windows-Kernel-Power'] and (EventID=107 or EventID=507)]]&lt;/Select&gt;&lt;Select Path="System"&gt;*[System[Provider[@Name='Microsoft-Windows-Power-Troubleshooter'] and EventID=1]]&lt;/Select&gt;&lt;/Query&gt;&lt;/QueryList&gt;</Subscription>
    </EventTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      <UserId>$CurrentUserSid</UserId>
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>$RunLevel</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>true</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <Hidden>false</Hidden>
    <ExecutionTimeLimit>PT2M</ExecutionTimeLimit>
    <Priority>7</Priority>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>powershell.exe</Command>
      <Arguments>-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File "$InstalledScript" $ExtraFlagStr</Arguments>
    </Exec>
  </Actions>
</Task>
"@

Register-ScheduledTask -TaskName $TaskName -Xml $TaskXml -Force | Out-Null
Write-Host "Registered Scheduled Task '$TaskName' ($RunLevel) -> $InstalledScript"

# Clear debounce lock so immediate dry-run executes cleanly
$LockFile = Join-Path $TargetDir "wake-recovery.lock"
if (Test-Path $LockFile) { Remove-Item $LockFile -Force }

Start-ScheduledTask -TaskName $TaskName
Start-Sleep -Seconds 5

$LogFile = Join-Path $TargetDir "wake-recovery.log"
if (Test-Path $LogFile) {
    Write-Host "`n=== Latest Wake Recovery Log ($LogFile) ==="
    Get-Content $LogFile -Tail 15
}
if ($IsAdmin -and -not $UserOnly) {
    Write-Host "`n=== Active IPv4 PortProxy Table ==="
    netsh interface portproxy show v4tov4
}
