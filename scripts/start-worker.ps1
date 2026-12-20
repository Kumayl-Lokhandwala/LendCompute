Set-Location (Join-Path $PSScriptRoot "..")
uv run --env-file .env mesh-agent run
