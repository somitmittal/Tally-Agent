<# Per-user uninstall. Keeps the paired state file by default so a
   reinstall does not need re-pairing; pass -RemoveState to delete it
   (the agent should then also be revoked in the admin console). #>
param(
    [string]$InstallDir = (Join-Path $env:LOCALAPPDATA "BridgeAI\Connector"),
    [switch]$RemoveState
)
$ErrorActionPreference = "Continue"
foreach ($lnk in @(
    (Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\Bridge Connector.lnk"),
    (Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\Startup\Bridge Connector.lnk"))) {
    Remove-Item -Force $lnk -ErrorAction SilentlyContinue
}
Remove-Item -Recurse -Force $InstallDir -ErrorAction SilentlyContinue
Remove-Item -Recurse -Force "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\BridgeConnector" -ErrorAction SilentlyContinue
if ($RemoveState) {
    Remove-Item -Force (Join-Path $env:USERPROFILE ".bridge-ai\agent-state.json") -ErrorAction SilentlyContinue
    Write-Host "Paired state removed. Revoke the agent in the admin console too."
}
Write-Host "Bridge connector uninstalled."
