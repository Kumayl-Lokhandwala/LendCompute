# LendCompute coordinator setup (Windows PowerShell). Run: powershell -ExecutionPolicy Bypass -File scripts\setup-coordinator.ps1
$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..")
if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    Write-Host "LendCompute needs uv (a Python package manager). Install it, open a new terminal, and run this again:"
    Write-Host '  powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"'
    Write-Host "  (details: https://docs.astral.sh/uv/getting-started/installation/)"
    exit 1
}
uv run lc setup coordinator @args
