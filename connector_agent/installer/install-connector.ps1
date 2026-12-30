<#
.SYNOPSIS
  One-click per-user install of the Bridge connector from the
  downloaded (unsigned) bundle. No admin rights, no inbound firewall
  rule, no listening port: the connector only makes outbound calls.

  What it does, in order, printing each step:
    1. Finds Python 3.11+ (py launcher or python on PATH).
    2. Creates a virtual environment in .venv-connector next to the
       bundle and installs the two runtime packages the Tally client
       needs (requests, defusedxml) into it.
    3. Optionally pairs with a one-time code you paste.
    4. Creates Desktop + Start Menu shortcuts and a Startup shortcut
       (auto-start at sign-in), all running the connector from the
       venv. Pass -NoStartup / -NoDesktopShortcut to skip those.
    5. Optionally starts the connector now.

  Honest status: this script and the bundle are UNSIGNED. Windows /
  SmartScreen may warn about unsigned scripts. Only run it from a
  bundle downloaded from your TallyBridge server whose SHA-256 you
  verified on the connector page. There is no tray app yet; the
  connector runs in a console window you can minimise.

.EXAMPLE
  Double-click install-connector.bat in the unzipped bundle, or:
  powershell -ExecutionPolicy Bypass -File install-connector.ps1 `
      -ServerUrl https://app.example.com -PairingCode XXXX-XXXX-XXXX

.EXAMPLE
  Remove shortcuts + venv (keeps paired state):
  powershell -ExecutionPolicy Bypass -File install-connector.ps1 -Uninstall
#>
param(
    [string]$ServerUrl = "",
    [string]$PairingCode = "",
    [string]$AgentName = "Office PC",
    [switch]$NoStartup,
    [switch]$NoDesktopShortcut,
    [switch]$NoStart,
    [switch]$Uninstall
)
$ErrorActionPreference = "Stop"

# Bundle root = folder containing connector_agent\ (this script lives
# in connector_agent\installer\, but also works if copied to the root).
$bundleRoot = $null
foreach ($candidate in @($PSScriptRoot, (Split-Path $PSScriptRoot -Parent),
                         (Split-Path (Split-Path $PSScriptRoot -Parent) -Parent),
                         (Get-Location).Path)) {
    if ($candidate -and (Test-Path (Join-Path $candidate "connector_agent\__main__.py"))) {
        $bundleRoot = (Resolve-Path $candidate).Path
        break
    }
}
if (-not $bundleRoot) {
    throw "Could not find connector_agent next to this script. Unzip the whole bundle first, then run install-connector.bat from inside it."
}
$venvDir = Join-Path $bundleRoot ".venv-connector"
$venvPython = Join-Path $venvDir "Scripts\python.exe"
$shell = New-Object -ComObject WScript.Shell
$desktopLnk = Join-Path ([Environment]::GetFolderPath("Desktop")) "Bridge Connector.lnk"
$startMenuLnk = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\Bridge Connector.lnk"
$startupLnk = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\Startup\Bridge Connector.lnk"

if ($Uninstall) {
    foreach ($lnk in @($desktopLnk, $startMenuLnk, $startupLnk)) {
        Remove-Item -Force $lnk -ErrorAction SilentlyContinue
    }
    Remove-Item -Recurse -Force $venvDir -ErrorAction SilentlyContinue
    Write-Host "Shortcuts and venv removed. Paired state kept at $env:USERPROFILE\.bridge-ai\agent-state.json"
    Write-Host "To fully unpair, revoke the agent in the web app and delete that state file."
    exit 0
}

Write-Host "Bridge connector one-click install (unsigned bundle - see header of this script)"
Write-Host "Bundle folder: $bundleRoot"
if ($bundleRoot -match "\\Downloads(\\|$)") {
    Write-Warning "This bundle is in Downloads. Move it to a permanent folder (e.g. C:\BridgeAI\Connector) first, or the shortcuts will break when Downloads is cleaned."
}

# 1. Find Python 3.11+
$pythonCmd = $null
foreach ($try in @(@("py", "-3"), @("python", $null), @("python3", $null))) {
    $exe = Get-Command $try[0] -ErrorAction SilentlyContinue
    if (-not $exe) { continue }
    $verArgs = @(); if ($try[1]) { $verArgs += $try[1] }
    $ver = & $exe.Source @verArgs -c "import sys; print('%d.%d' % sys.version_info[:2])" 2>$null
    if ($ver -and ([version]$ver -ge [version]"3.11")) {
        $pythonCmd = @($exe.Source) + $verArgs
        Write-Host "Found Python $ver at $($exe.Source)"
        break
    }
}
if (-not $pythonCmd) {
    throw "Python 3.11+ not found. Install it from https://www.python.org/downloads/ (tick 'Add python.exe to PATH'), then run this again."
}

# 2. venv + runtime deps (only what the Tally client imports)
if (-not (Test-Path $venvPython)) {
    Write-Host "Creating virtual environment in $venvDir ..."
    & $pythonCmd[0] @($pythonCmd[1..($pythonCmd.Count - 1)]) -m venv $venvDir
    if ($LASTEXITCODE -ne 0) { throw "venv creation failed." }
} else {
    Write-Host "Reusing existing venv at $venvDir"
}
Write-Host "Installing connector runtime packages (requests, defusedxml) into the venv ..."
& $venvPython -m pip install --disable-pip-version-check --quiet "requests>=2.31" "defusedxml>=0.7.1"
if ($LASTEXITCODE -ne 0) { throw "pip install failed (check internet access on this PC)." }

# Server URL: parameter, else prompt (Enter skips pairing for now).
if (-not $ServerUrl) {
    $ServerUrl = Read-Host "TallyBridge server address (e.g. https://app.example.com, Enter to skip pairing)"
}
$ServerUrl = $ServerUrl.Trim().TrimEnd("/")
if ($ServerUrl -and $ServerUrl -notmatch "^https://" -and $ServerUrl -notmatch "^http://(localhost|127\.0\.0\.1)(:|/|$)") {
    throw "ServerUrl must be https:// (plain http is only allowed for localhost development)."
}

# 3. Optional pairing
$paired = $false
if ($ServerUrl) {
    if (-not $PairingCode) {
        $PairingCode = Read-Host "One-time pairing code from Connect Tally in the web app (Enter to skip)"
    }
    if ($PairingCode) {
        Write-Host "Pairing with $ServerUrl ..."
        Push-Location $bundleRoot
        try {
            & $venvPython -m connector_agent --server $ServerUrl pair --code $PairingCode.Trim() --name $AgentName
            if ($LASTEXITCODE -ne 0) { throw "Pairing failed - check the code has not expired (15 minutes) and TallyBridge is reachable." }
            $paired = $true
        } finally { Pop-Location }
    }
}

# 4. Shortcuts (Desktop, Start Menu, Startup auto-start)
$runArgs = if ($ServerUrl) { "-m connector_agent --server $ServerUrl run --executor tally" }
           else { "-m connector_agent run --executor tally" }
function New-ConnectorShortcut($Path) {
    $dir = Split-Path $Path -Parent
    if (-not (Test-Path $dir)) { New-Item -ItemType Directory -Force -Path $dir | Out-Null }
    $lnk = $shell.CreateShortcut($Path)
    $lnk.TargetPath = $venvPython
    $lnk.Arguments = $runArgs
    $lnk.WorkingDirectory = $bundleRoot
    $lnk.Description = "Bridge AI connector for TallyPrime (outbound only, unsigned bundle)"
    $lnk.Save()
    Write-Host "Shortcut: $Path"
}
if (-not $NoDesktopShortcut) { New-ConnectorShortcut $desktopLnk }
New-ConnectorShortcut $startMenuLnk
if (-not $NoStartup) {
    New-ConnectorShortcut $startupLnk
    Write-Host "Auto-start at sign-in is ON (Startup shortcut). Delete that shortcut to turn it off."
}

Write-Host ""
Write-Host "Installed. Connector folder: $bundleRoot"
if (-not $paired) {
    Write-Host "Not paired yet. In the web app open Connect Tally, mint a code, then run:"
    Write-Host "  `"$venvPython`" -m connector_agent --server <your-server> pair --code XXXX-XXXX-XXXX --name `"$AgentName`""
    Write-Host "  (from $bundleRoot), then start the Bridge Connector shortcut."
}
Write-Host "Keep TallyPrime open with your company and its connectivity server enabled."
Write-Host "Uninstall: powershell -ExecutionPolicy Bypass -File `"$PSCommandPath`" -Uninstall"

# 5. Start now (unless skipped or unpaired with no server configured)
if (-not $NoStart -and $ServerUrl) {
    Write-Host "Starting the connector now (minimise its window; closing it stops posting until next sign-in) ..."
    Start-Process -FilePath $venvPython -ArgumentList $runArgs -WorkingDirectory $bundleRoot
}
