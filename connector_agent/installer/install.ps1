<#
.SYNOPSIS
  Per-user install of the Bridge connector (no admin rights needed).
  Outbound HTTPS only: this script adds NO inbound firewall rule and
  opens NO listening port. Pairing is done afterwards with the one-time
  code from the admin console pairing wizard.
.EXAMPLE
  powershell -ExecutionPolicy Bypass -File install.ps1 -ExePath .\BridgeConnector.exe -ServerUrl https://app.example.com
#>
param(
    [Parameter(Mandatory = $true)][string]$ExePath,
    [string]$ServerUrl = "",
    [string]$InstallDir = (Join-Path $env:LOCALAPPDATA "BridgeAI\Connector"),
    [switch]$NoStartup,
    [switch]$RequireSigned
)
$ErrorActionPreference = "Stop"
if (-not (Test-Path $ExePath)) { throw "Exe not found: $ExePath" }
$sig = Get-AuthenticodeSignature $ExePath
if ($sig.Status -ne "Valid") {
    Write-Warning "BridgeConnector.exe is NOT code-signed (status: $($sig.Status)). Windows SmartScreen may warn. Only continue if you downloaded it from your Bridge AI server and verified its SHA-256."
    if ($RequireSigned) { throw "Refusing unsigned exe (-RequireSigned)." }
} else {
    Write-Host "Code signature valid: $($sig.SignerCertificate.Subject)"
}
if ($ServerUrl -and $ServerUrl -notmatch '^https://') {
    throw "ServerUrl must be https:// (the connector refuses plain HTTP except localhost)."
}
New-Item -ItemType Directory -Force -Path $InstallDir | Out-Null
$dest = Join-Path $InstallDir "BridgeConnector.exe"
Copy-Item -Force $ExePath $dest

# Config stub the tray/CLI reads; state (paired token) lives separately
# in %USERPROFILE%\.bridge-ai\agent-state.json and is never overwritten.
$config = [ordered]@{
    server_url = $ServerUrl
    tally_url  = "http://localhost:9000"
    executor   = "tally"
}
$configPath = Join-Path $InstallDir "connector-config.json"
if (-not (Test-Path $configPath)) {
    $config | ConvertTo-Json | Set-Content -Encoding UTF8 $configPath
}

$shell = New-Object -ComObject WScript.Shell
function New-Shortcut($Path) {
    $lnk = $shell.CreateShortcut($Path)
    $lnk.TargetPath = $dest
    $lnk.Arguments = if ($ServerUrl) { "--server $ServerUrl run --executor tally" } else { "run --executor tally" }
    $lnk.WorkingDirectory = $InstallDir
    $lnk.Description = "Bridge AI connector for TallyPrime (outbound only)"
    $lnk.Save()
}
$startMenu = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\Bridge Connector.lnk"
New-Shortcut $startMenu
if (-not $NoStartup) {
    $startup = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\Startup\Bridge Connector.lnk"
    New-Shortcut $startup
}

# Per-user uninstall entry (Settings > Apps).
$uninstallKey = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\BridgeConnector"
New-Item -Force -Path $uninstallKey | Out-Null
Set-ItemProperty $uninstallKey DisplayName "Bridge AI Connector for TallyPrime"
Set-ItemProperty $uninstallKey DisplayVersion "0.1.0-scaffold"
Set-ItemProperty $uninstallKey Publisher "Bridge AI"
Set-ItemProperty $uninstallKey InstallLocation $InstallDir
Set-ItemProperty $uninstallKey UninstallString "powershell -ExecutionPolicy Bypass -File `"$InstallDir\uninstall.ps1`""
Copy-Item -Force (Join-Path $PSScriptRoot "uninstall.ps1") (Join-Path $InstallDir "uninstall.ps1") -ErrorAction SilentlyContinue

Write-Host "Installed to $InstallDir"
Write-Host "Next: open the admin console pairing wizard, mint a code, and enter it in the connector."
Write-Host "Until the tray UI ships, pair once from a terminal:"
Write-Host "  `"$dest`" --server $ServerUrl pair --code XXXX-XXXX-XXXX --name `"Office PC`""
