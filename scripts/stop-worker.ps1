# Stop lending this machine. Running jobs get 30 seconds to save a checkpoint and are handed back
# to the coordinator, which moves them to another machine. Add -Force to end the worker at once.
param([switch]$Force)
Set-Location (Join-Path $PSScriptRoot "..")
if ($Force) { uv run --env-file .env mesh-agent stop --force } else { uv run --env-file .env mesh-agent stop }
exit $LASTEXITCODE
