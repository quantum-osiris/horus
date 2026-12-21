# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0
<#
.SYNOPSIS
  Builds (optional), signature-verifies, and installs `org.horus.app` + `org.horus.keyboard` onto Galaxy Z Fold 8.
#>
[CmdletBinding()]
param(
    [switch]$BuildFirst,
    [string]$WirelessEndpoint = "",
    [int]$WaitTimeoutSec = 25
)

$ErrorActionPreference = "Stop"
$ExpectedSigner = "14655b0c1614b622eb6f2627dd91e93db6c190a027e5ccbf2ba94e8a47a719a9"
$WslRepo = "/home/osiris/src/quantum-osiris/horus"

# 1. Ensure WSL2 Linux adb does not steal port 5037 from Windows USB adb.exe
& wsl.exe -d Ubuntu-D -- sh -c "pkill -f '/Android/Sdk/platform-tools/adb' >/dev/null 2>&1 || true"

if ($BuildFirst) {
    Write-Host "Building :app:assembleDebug :keyboard:assembleDebug in WSL2 Ubuntu-D..."
    & wsl.exe -d Ubuntu-D -- bash -lc "cd $WslRepo/android && JAVA_HOME=/home/osiris/.jdks/temurin-17 ANDROID_HOME=/home/osiris/Android/Sdk ./gradlew --no-daemon :app:assembleDebug :keyboard:assembleDebug"
    if ($LASTEXITCODE -ne 0) { throw "Gradle build failed with exit code $LASTEXITCODE" }
}

# 2. Verify APK signatures inside WSL2 before touching the phone
$verifyCmd = @"
set -e
JAVA_HOME=/home/osiris/.jdks/temurin-17
APKSIGNER=/home/osiris/Android/Sdk/build-tools/36.0.0/lib/apksigner.jar
for apk in "$WslRepo/android/app/build/outputs/apk/debug/app-debug.apk" "$WslRepo/android/keyboard/build/outputs/apk/debug/keyboard-debug.apk"; do
  out=`$"`$JAVA_HOME/bin/java" -jar "`$APKSIGNER" verify --print-certs "`$apk"`
  echo "`$out" | grep -q "$ExpectedSigner"
done
echo "SIGNER_MATCH_OK"
"@
$sigOut = (& wsl.exe -d Ubuntu-D -- bash -c $verifyCmd) -join "`n"
if ($sigOut -notmatch "SIGNER_MATCH_OK") {
    throw "APK signature check failed; refusing install to protect existing Fold 8 app data."
}
Write-Host "Verified SIGNER_MATCH ($($ExpectedSigner.Substring(0, 12))...) on both APKs."

# 3. Locate Windows adb.exe
$winGetAdb = Get-ChildItem -Path "$env:LOCALAPPDATA\Microsoft\WinGet\Packages\Google.PlatformTools_*\platform-tools\adb.exe" -ErrorAction SilentlyContinue |
    Select-Object -First 1 -ExpandProperty FullName
$adbExe = @(
    (Get-Command adb.exe -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source -ErrorAction SilentlyContinue),
    $winGetAdb,
    "$env:LOCALAPPDATA\Android\Sdk\platform-tools\adb.exe"
) | Where-Object { $_ -and (Test-Path $_) } | Select-Object -First 1

if (-not $adbExe) { throw "Windows adb.exe not found." }
& $adbExe start-server | Out-Null

if ($WirelessEndpoint) {
    & $adbExe connect $WirelessEndpoint
}

Write-Host "Checking for connected Galaxy Z Fold 8 (waiting up to ${WaitTimeoutSec}s)..."
$deadline = (Get-Date).AddSeconds($WaitTimeoutSec)
$serial = $null
while ((Get-Date) -lt $deadline) {
    $devs = & $adbExe devices
    $match = $devs | Where-Object { $_ -match '^([^\s]+)\s+device$' } | Select-Object -First 1
    if ($match -match '^([^\s]+)\s+device$') {
        $serial = $Matches[1]
        break
    }
    Start-Sleep -Seconds 1
}

if (-not $serial) {
    throw "No authorized Android device detected within ${WaitTimeoutSec}s. Plug in USB-C (or enable Wireless Debugging) and re-run."
}

$AppApkWin = "\\wsl.localhost\Ubuntu-D\home\osiris\src\quantum-osiris\horus\android\app\build\outputs\apk\debug\app-debug.apk"
$KbdApkWin = "\\wsl.localhost\Ubuntu-D\home\osiris\src\quantum-osiris\horus\android\keyboard\build\outputs\apk\debug\keyboard-debug.apk"

Write-Host "Installing org.horus.app onto $serial..."
& $adbExe -s $serial install -r $AppApkWin
if ($LASTEXITCODE -ne 0) { throw "org.horus.app install -r failed." }

Write-Host "Installing org.horus.keyboard onto $serial..."
& $adbExe -s $serial install -r $KbdApkWin
if ($LASTEXITCODE -ne 0) { throw "org.horus.keyboard install -r failed." }

& $adbExe -s $serial reverse tcp:8776 tcp:8777
& $adbExe -s $serial reverse tcp:8790 tcp:8790
Write-Host "Active USB reverse tunnels on ${serial}:"
& $adbExe -s $serial reverse --list

& $adbExe -s $serial shell am start -n org.horus.app/.MainActivity
Write-Host "HORUS & NEXUS APKs installed and launched on $serial."
