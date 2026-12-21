# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0
<#
.SYNOPSIS
  Hardened HORUS Node Beta S3/S4/S0ix wake, logon, LAN TLS link, and Fold 8 USB ADB recovery.

.DESCRIPTION
  Fixes three architectural issues in generic WSL portproxy scripts:
  1. ZERO-TRUST PORT HYGIENE: Never exposes plaintext HORUS (:8775) or worker (:8790) on 0.0.0.0.
     Only forwards TCP 8776 (what the paired phone dials) -> 127.0.0.1:8777 (TLS-pinned,
     HMAC-paired `horus-link.service` under `.wslconfig` `networkingMode=Mirrored`, falling back
     to WSL eth0 IP only if NAT mode is used). Removes any accidental 0.0.0.0:8775/8777 rules.
  2. WSL2 SYSTEMD RECOVERY: Wakes `Ubuntu-D`, ensures `horus.service`, `horus-link.service`,
     `horus-ide.service`, and `osiris-cli-worker.service` are active, and verifies `/healthz`.
  3. WINDOWS ADB OWNERSHIP & USB REVERSE: Clears any WSL2 Linux `adb` daemon that could collide
     on 127.0.0.1:5037, starts Windows `adb.exe` (which `horus-link.service`'s `UsbTunnel` tracks
     continuously via `host:track-devices` for instant USB plug-in rebinding), and immediately
     binds `tcp:8776 -> tcp:8777` and `tcp:8790 -> tcp:8790` on any connected Android device.
#>
[CmdletBinding()]
param(
    [string]$WslDistro = "Ubuntu-D",
    [int]$PhoneListenPort = 8776,
    [int]$WslLinkTargetPort = 8777,
    [int[]]$ExtraUsbReversePorts = @(8790),
    [string]$PreferredSsid = "Osiris",
    [switch]$SwitchPreferredSsidToPrivate,
    [switch]$UserScopeOnly,
    [string]$AdbExeOverride = ""
)

$ErrorActionPreference = "Stop"

$IsAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator
)
$BaseDir = if ($IsAdmin -and -not $UserScopeOnly) { "C:\ProgramData\Horus" } else { Join-Path $env:LOCALAPPDATA "Horus" }
$LogPath = Join-Path $BaseDir "wake-recovery.log"
$LockPath = Join-Path $BaseDir "wake-recovery.lock"
New-Item -ItemType Directory -Path $BaseDir -Force | Out-Null

function Write-HorusLog {
    param([string]$Level, [string]$Message)
    $ts = (Get-Date).ToString("yyyy-MM-dd HH:mm:ss.fff")
    $line = "$ts [$Level] $Message"
    Add-Content -Path $LogPath -Value $line -Encoding UTF8
    $lines = Get-Content -Path $LogPath -ErrorAction SilentlyContinue
    if ($lines -and $lines.Count -gt 250) {
        $lines | Select-Object -Last 250 | Set-Content -Path $LogPath -Encoding UTF8
    }
}

function Test-LocalTcpPort {
    param([int]$Port, [int]$TimeoutMs = 750)
    $tcp = New-Object System.Net.Sockets.TcpClient
    try {
        $ar = $tcp.BeginConnect("127.0.0.1", $Port, $null, $null)
        return ($ar.AsyncWaitHandle.WaitOne($TimeoutMs, $false) -and $tcp.Connected)
    } catch {
        return $false
    } finally {
        $tcp.Close()
    }
}

# --- 1. 15-Second Debounce Lock (Event 107 + 507 + Power-Troubleshooter 1) ---
if (Test-Path $LockPath) {
    $lastRun = (Get-Item $LockPath).LastWriteTimeUtc
    $elapsedSec = ((Get-Date).ToUniversalTime() - $lastRun).TotalSeconds
    if ($elapsedSec -lt 15) {
        Write-HorusLog "INFO" "Skipped duplicate wake trigger ($([math]::Round($elapsedSec, 1))s since previous run)."
        exit 0
    }
}
Set-Content -Path $LockPath -Value ([DateTime]::UtcNow.ToString("o")) -Encoding ASCII
Write-HorusLog "INFO" "=== Starting HORUS Node Beta recovery (Admin=$IsAdmin) ==="

try {
    Start-Sleep -Milliseconds 1500

    # --- 2. Optional Private Wi-Fi Profile Guard (Admin only) ---
    if ($IsAdmin -and $SwitchPreferredSsidToPrivate) {
        $prof = Get-NetConnectionProfile -ErrorAction SilentlyContinue |
            Where-Object { $_.Name -eq $PreferredSsid -and $_.NetworkCategory -ne "Private" }
        if ($prof) {
            Set-NetConnectionProfile -InterfaceIndex $prof.InterfaceIndex -NetworkCategory Private
            Write-HorusLog "INFO" "Switched '$PreferredSsid' to Private firewall profile."
        }
    }

    # --- 3. Wake WSL2 Ubuntu-D & Ensure HORUS Systemd User Services Are Active ---
    $wslExe = "$env:SystemRoot\System32\wsl.exe"
    if (-not (Test-Path $wslExe)) {
        throw "wsl.exe not found at $wslExe"
    }

    $wslAwake = $false
    for ($attempt = 1; $attempt -le 5; $attempt++) {
        $svcCmd = 'export XDG_RUNTIME_DIR="/run/user/$(id -u)"; ' +
                  'pkill -f "/Android/Sdk/platform-tools/adb" >/dev/null 2>&1 || true; ' +
                  'systemctl --user start horus.service horus-link.service horus-ide.service osiris-cli-worker.service >/dev/null 2>&1 || true'
        & $wslExe -d $WslDistro -- sh -c $svcCmd 2>&1 | Out-Null
        try {
            $resp = Invoke-RestMethod -Uri "http://127.0.0.1:8775/healthz" -TimeoutSec 3 -ErrorAction Stop
            if ($resp -and $resp.status -eq "ok") {
                $wslAwake = $true
                break
            }
        } catch {
            # Fallback for non-mirrored NAT mode: probe inside WSL2
            $inWsl = (& $wslExe -d $WslDistro -- python3 -c "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:8775/healthz', timeout=3).read().decode())" 2>&1) -join ""
            if ($inWsl -match '"status"\s*:\s*"ok"') {
                $wslAwake = $true
                break
            }
        }
        Write-HorusLog "WARN" "WSL2 '$WslDistro' HORUS healthz attempt $attempt/5 pending; retrying in 2s..."
        Start-Sleep -Seconds 2
    }

    if ($wslAwake) {
        Write-HorusLog "INFO" "WSL2 '$WslDistro' HORUS /healthz OK; systemd services active."
    } else {
        Write-HorusLog "WARN" "WSL2 '$WslDistro' /healthz did not report ok within retry window."
    }

    # --- 4. Refresh Zero-Trust LAN PortProxy (ONLY TCP 8776 -> TLS 8777; NEVER plaintext 8775) ---
    if ($IsAdmin -and -not $UserScopeOnly) {
        foreach ($forbiddenPort in @(8775, 8777, 8790)) {
            & netsh interface portproxy delete v4tov4 listenport=$forbiddenPort listenaddress=0.0.0.0 2>&1 | Out-Null
        }

        $targetHost = "127.0.0.1"
        if (-not (Test-LocalTcpPort -Port $WslLinkTargetPort)) {
            $rawIp = (& $wslExe -d $WslDistro -- sh -c "hostname -I" 2>&1) -join " "
            $candIp = $rawIp.Trim().Split(" ", [System.StringSplitOptions]::RemoveEmptyEntries) |
                Where-Object { $_ -match '^\d{1,3}(\.\d{1,3}){3}$' -and $_ -notlike '127.*' } |
                Select-Object -First 1
            if ($candIp) { $targetHost = $candIp }
        }

        & netsh interface portproxy delete v4tov4 listenport=$PhoneListenPort listenaddress=0.0.0.0 2>&1 | Out-Null
        $addOut = & netsh interface portproxy add v4tov4 listenport=$PhoneListenPort listenaddress=0.0.0.0 connectport=$WslLinkTargetPort connectaddress=$targetHost 2>&1
        if ($LASTEXITCODE -ne 0) {
            Write-HorusLog "ERROR" "portproxy failed on 0.0.0.0:$PhoneListenPort -> ${targetHost}:${WslLinkTargetPort}: $addOut"
        } else {
            Write-HorusLog "INFO" "Refreshed TLS phone link portproxy 0.0.0.0:$PhoneListenPort -> ${targetHost}:${WslLinkTargetPort}"
        }

        if (-not (Get-NetFirewallRule -DisplayName "HORUS phone link" -ErrorAction SilentlyContinue)) {
            New-NetFirewallRule -DisplayName "HORUS phone link" `
                -Direction Inbound -Action Allow -Protocol TCP -LocalPort $PhoneListenPort `
                -RemoteAddress LocalSubnet -Profile Private | Out-Null
            Write-HorusLog "INFO" "Created Private LocalSubnet firewall rule for TCP $PhoneListenPort."
        }
    }

    # --- 5. Start Windows ADB Server (127.0.0.1:5037) & Re-bind Fold 8 USB Reverse Tunnels ---
    $winGetAdb = Get-ChildItem -Path "$env:LOCALAPPDATA\Microsoft\WinGet\Packages\Google.PlatformTools_*\platform-tools\adb.exe" -ErrorAction SilentlyContinue |
        Select-Object -First 1 -ExpandProperty FullName
    $adbCandidates = @(
        $AdbExeOverride,
        (Get-Command adb.exe -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source -ErrorAction SilentlyContinue),
        $winGetAdb,
        "$env:LOCALAPPDATA\Android\Sdk\platform-tools\adb.exe",
        "C:\Android\Sdk\platform-tools\adb.exe"
    ) | Where-Object { $_ -and (Test-Path $_) }

    $adbExe = $adbCandidates | Select-Object -First 1
    if (-not $adbExe) {
        Write-HorusLog "WARN" "Windows adb.exe not found; skipped USB reverse rebind."
    } else {
        & $adbExe start-server 2>&1 | Out-Null
        $devicesRaw = & $adbExe devices 2>&1
        $onlineSerials = $devicesRaw |
            Where-Object { $_ -match '^([^\s]+)\s+device$' } |
            ForEach-Object { $Matches[1] }

        if (-not $onlineSerials -or $onlineSerials.Count -eq 0) {
            Write-HorusLog "INFO" "Windows adb.exe active on 127.0.0.1:5037 (horus-link UsbTunnel armed for instant USB plug-in)."
        } else {
            foreach ($serial in $onlineSerials) {
                & $adbExe -s $serial reverse "tcp:$PhoneListenPort" "tcp:$WslLinkTargetPort" 2>&1 | Out-Null
                foreach ($ep in $ExtraUsbReversePorts) {
                    & $adbExe -s $serial reverse "tcp:$ep" "tcp:$ep" 2>&1 | Out-Null
                }
                $activeList = (& $adbExe -s $serial reverse --list 2>&1) -join "; "
                Write-HorusLog "INFO" "Re-bound adb reverse on '$serial': [$activeList]"
            }
        }
    }

    Write-HorusLog "INFO" "=== HORUS Node Beta recovery completed cleanly ==="
} catch {
    Write-HorusLog "ERROR" "Wake recovery error: $($_.Exception.Message)"
    exit 1
}
