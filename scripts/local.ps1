# local.ps1 — Launch local coding agent for Forge
#
# Usage:
#   .\scripts\local.ps1                          # interactive session (qwen2.5-coder)
#   .\scripts\local.ps1 --model ollama/llama3.1:8b   # use general model
#   .\scripts\local.ps1 src/forge/query.py       # open with a file pre-loaded

$env:PATH = "C:\Users\Mateusz\.local\bin;$env:PATH"

Set-Location C:\Forge

Write-Host ""
Write-Host "  Forge local agent" -ForegroundColor Cyan
Write-Host "  Model : qwen2.5-coder:7b (Ollama)" -ForegroundColor Gray
Write-Host "  Cwd   : C:\Forge" -ForegroundColor Gray
Write-Host ""
Write-Host "  Delegate trivial tasks here." -ForegroundColor Yellow
Write-Host "  Architecture and design stays with Copilot." -ForegroundColor Yellow
Write-Host ""

aider @args
