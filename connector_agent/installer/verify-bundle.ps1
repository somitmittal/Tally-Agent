<#
.SYNOPSIS
  Verify this unsigned connector bundle against its MANIFEST.json
  SHA-256 hashes before running anything from it. This proves the
  files match what the server packaged; it is NOT code signing and
  does not prove publisher identity (no certificate yet — see
  README.md "Code signing" for the release steps).
.EXAMPLE
  powershell -ExecutionPolicy Bypass -File verify-bundle.ps1
#>
param([string]$BundleRoot = (Split-Path -Parent (Split-Path -Parent $PSScriptRoot)))
$ErrorActionPreference = "Stop"
$manifestPath = Join-Path $BundleRoot "MANIFEST.json"
if (-not (Test-Path $manifestPath)) {
    # When run from the unzipped bundle root layout.
    $manifestPath = Join-Path $PSScriptRoot "..\MANIFEST.json"
}
if (-not (Test-Path $manifestPath)) { throw "MANIFEST.json not found near $BundleRoot" }
$manifest = Get-Content $manifestPath -Raw | ConvertFrom-Json
Write-Host "Bundle: $($manifest.name) $($manifest.version) signed=$($manifest.signed)"
if (-not $manifest.signed) {
    Write-Warning "UNSIGNED developer bundle: hashes prove integrity, not publisher identity."
}
$root = Split-Path -Parent (Resolve-Path $manifestPath)
$parent = Split-Path -Parent $root
$failed = 0
foreach ($prop in $manifest.files.PSObject.Properties) {
    # Manifest keys are bridge-connector/<path>; resolve from parent.
    $path = Join-Path $parent ($prop.Name -replace '/', '\')
    if (-not (Test-Path $path)) {
        Write-Host "MISSING $($prop.Name)"; $failed++; continue
    }
    $actual = (Get-FileHash $path -Algorithm SHA256).Hash.ToLower()
    if ($actual -ne $prop.Value.ToLower()) {
        Write-Host "MISMATCH $($prop.Name)"; $failed++
    }
}
if ($failed -gt 0) { throw "$failed file(s) failed verification. Do not run this bundle; re-download it." }
Write-Host "All $($manifest.files.PSObject.Properties.Count) files match MANIFEST.json."
