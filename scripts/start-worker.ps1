Set-Location (Join-Path $PSScriptRoot "..")
uv run --env-file .env lc-agent run
