Set-Location (Join-Path $PSScriptRoot "..")
uv run --env-file .env python -m coordinator.app
