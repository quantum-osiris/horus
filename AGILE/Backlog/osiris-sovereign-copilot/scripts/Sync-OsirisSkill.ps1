<#
.SYNOPSIS
  Validate this skill's master copy through WSL, optionally copy it into
  Windows agent folders, then run scripts/sync-skill.sh in WSL to mirror it
  into the quantum-osiris workspace.
.DESCRIPTION
  Validation always runs scripts/check-skill.py with python3 inside WSL (the
  same checker sync-skill.sh uses), so WSL must be available. Nothing is
  deleted and nothing is committed. With -WindowsHome it also copies to
    %USERPROFILE%\.copilot\skills\<name>        GitHub Copilot personal skills
    %USERPROFILE%\.agents\skills\<name>         cross-CLI global store
    %USERPROFILE%\.gemini\config\skills\<name>  Antigravity global skills
  -SkipWslMirror (alias -SkipWsl) skips only the WSL workspace mirror.
  -WhatIf previews the Windows copies and passes --dry-run to WSL.
.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -File .\Sync-OsirisSkill.ps1
.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -File .\Sync-OsirisSkill.ps1 -WindowsHome -WslArgs '--home'
#>
[CmdletBinding(SupportsShouldProcess = $true)]
param(
    [switch]$WindowsHome,
    [Alias('SkipWsl')][switch]$SkipWslMirror,
    [string]$Distro = 'Ubuntu',
    [string[]]$WslArgs = @()
)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version 2.0

function Fail([string]$Message) { [Console]::Error.WriteLine("FAIL: $Message"); exit 1 }
function Get-Sha256Hex([string]$Path) {
    $sha = [System.Security.Cryptography.SHA256]::Create()
    try { return ([System.BitConverter]::ToString($sha.ComputeHash([System.IO.File]::ReadAllBytes($Path)))).Replace("-", "").ToLowerInvariant() }
    finally { $sha.Dispose() }
}

$src = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).ProviderPath
$name = Split-Path -Leaf $src
if ($name -cnotmatch '^[a-z0-9]+(-[a-z0-9]+)*$' -or $name.Length -gt 64) { Fail "folder name '$name' is not a valid skill name" }
if (-not (Test-Path -LiteralPath (Join-Path $src 'SKILL.md') -PathType Leaf)) { Fail "no SKILL.md in $src" }

# ---- resolve the master inside WSL; simple tokens only (PowerShell 5.1 quoting) ----
$wslSrc = (& wsl.exe -d $Distro -e wslpath -a -u ($src -replace '\\', '/') | Out-String).Trim()
if ($LASTEXITCODE -ne 0 -or -not $wslSrc) { Fail "wslpath failed for $src in WSL distro '$Distro'" }
if ($wslSrc -match '[\s''"`$;&|]') { Fail "WSL path '$wslSrc' contains spaces or shell characters; move the master to a plain path" }

# ---- validate with the shared checker before any write ----
& wsl.exe -d $Distro -e python3 -I "$wslSrc/scripts/check-skill.py" $wslSrc
if ($LASTEXITCODE -ne 0) { Fail "validation failed (check-skill.py exit $LASTEXITCODE); nothing was copied" }

# The skill is SKILL.md, references/*.md and scripts/*.sh|*.ps1|*.py. Anything else stays behind.
$files = @('SKILL.md')
$refDir = Join-Path $src 'references'
if (Test-Path -LiteralPath $refDir) {
    $files += @(Get-ChildItem -LiteralPath $refDir -File | Where-Object { $_.Extension -eq '.md' } |
        ForEach-Object { 'references/' + $_.Name })
}
$scriptDir = Join-Path $src 'scripts'
if (Test-Path -LiteralPath $scriptDir) {
    $files += @(Get-ChildItem -LiteralPath $scriptDir -File | Where-Object { @('.sh', '.ps1', '.py') -contains $_.Extension } |
        ForEach-Object { 'scripts/' + $_.Name })
}

# ---- optional Windows targets: copy and verify, never delete ----
if ($WindowsHome) {
    $targets = @(
        (Join-Path $env:USERPROFILE ".copilot\skills\$name"),
        (Join-Path $env:USERPROFILE ".agents\skills\$name"),
        (Join-Path $env:USERPROFILE ".gemini\config\skills\$name")
    )
    foreach ($dst in $targets) {
        if ((Split-Path -Leaf $dst) -cne $name) { Fail "refusing target $dst" }
        if ((Test-Path -LiteralPath $dst) -and ((Resolve-Path -LiteralPath $dst).ProviderPath -eq $src)) {
            Write-Host "skip $dst (this is the master)"; continue
        }
        foreach ($f in $files) {
            $from = Join-Path $src $f
            $to = Join-Path $dst $f
            if ($PSCmdlet.ShouldProcess($to, 'copy skill file')) {
                New-Item -ItemType Directory -Force -Path (Split-Path -Parent $to) | Out-Null
                Copy-Item -LiteralPath $from -Destination $to -Force
                if ((Get-Sha256Hex $from) -ne (Get-Sha256Hex $to)) { Fail "hash mismatch after copy: $to" }
            }
        }
        if ($WhatIfPreference) { Write-Host "PLAN copy $dst"; continue }
        $dstRoot = (Resolve-Path -LiteralPath $dst).ProviderPath.TrimEnd('\')
        $present = @(Get-ChildItem -LiteralPath $dstRoot -File -Recurse | ForEach-Object {
                $_.FullName.Substring($dstRoot.Length + 1).Replace('\', '/') })
        foreach ($p in $present) { if ($files -notcontains $p) { Write-Host "  stale, left in place: $dstRoot\$p" } }
        Write-Host "OK copy $dst ($($files.Count) files, sha256 checked)"
    }
}

# ---- WSL workspace mirror ----
if (-not $SkipWslMirror) {
    $normArgs = @($WslArgs | ForEach-Object { $_ -split ',' } | Where-Object { $_ })
    $wslCmd = @('-d', $Distro, '-e', 'bash', "$wslSrc/scripts/sync-skill.sh", '--src', $wslSrc) + $normArgs
    if ($WhatIfPreference -and ($normArgs -notcontains '--dry-run')) { $wslCmd += '--dry-run' }
    & wsl.exe @wslCmd
    if ($LASTEXITCODE -ne 0) { Fail "WSL sync exited with code $LASTEXITCODE" }
}
