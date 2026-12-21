# Stop the coordinator. Workers keep retrying and reconnect when you start it again; jobs they are
# running carry on meanwhile and report back then. `tailscale serve` stays configured.
Set-Location (Join-Path $PSScriptRoot "..")
uv run --env-file .env python -m coordinator.app stop
exit $LASTEXITCODE
