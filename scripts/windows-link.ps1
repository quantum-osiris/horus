# Lets a paired phone on this PC's local network reach `horus link` inside WSL.
# Run elevated. -Remove undoes it. The link itself still requires a paired device's token.
param([switch]$Remove, [int]$Port = 8776, [int]$Target = 8777)
$ErrorActionPreference = "Stop"
$rule = "HORUS phone link"
netsh interface portproxy delete v4tov4 listenaddress=0.0.0.0 listenport=$Port | Out-Null
Get-NetFirewallRule -DisplayName $rule -ErrorAction SilentlyContinue | Remove-NetFirewallRule
if (-not $Remove) {
    netsh interface portproxy add v4tov4 listenaddress=0.0.0.0 listenport=$Port connectaddress=127.0.0.1 connectport=$Target | Out-Null
    New-NetFirewallRule -DisplayName $rule -Direction Inbound -Action Allow -Protocol TCP -LocalPort $Port `
        -RemoteAddress LocalSubnet -Profile Any | Out-Null
}
netsh interface portproxy show v4tov4
Start-Sleep -Seconds 3
