# One-time setup that needs administrator rights.
# Start menu > type "PowerShell" > right-click > "Run as administrator", then paste:
#   powershell -ExecutionPolicy Bypass -File D:\0_Github_Repos\automa_ai\setup_admin.ps1

# 1. Untick "Allow the computer to turn off this device to save power" on the Wi-Fi card
#    (Device Manager setting; prevents silent disconnects with the lid closed).
Get-NetAdapter -Physical | Where-Object { $_.Name -match 'Wi-?Fi' } | ForEach-Object {
    $pnp = $_.PnPDeviceID
    $pm = Get-CimInstance -Namespace root\wmi -ClassName MSPower_DeviceEnable |
        Where-Object { $_.InstanceName -like "$pnp*" }
    if ($pm) {
        $pm | Set-CimInstance -Property @{ Enable = $false }
        Write-Host "Wi-Fi power saving disabled on $($_.Name)"
    } else {
        Write-Host "No power-management switch exposed for $($_.Name) (nothing to change)"
    }
}

# 2. Let ONLY your own Tailscale devices (100.64.0.0/10) reach the server on port 8787,
#    on any network (home, cafe, campus). Everyone else on public Wi-Fi stays blocked.
Remove-NetFirewallRule -DisplayName "automa server" -ErrorAction SilentlyContinue
New-NetFirewallRule -DisplayName "automa server" -Direction Inbound -Protocol TCP -LocalPort 8787 `
    -RemoteAddress 100.64.0.0/10 -Action Allow -Profile Any | Out-Null
Write-Host "Firewall: port 8787 open to Tailscale devices only"
