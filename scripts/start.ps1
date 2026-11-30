$ErrorActionPreference = "Stop"

$projectRoot = Split-Path -Parent $PSScriptRoot
Set-Location $projectRoot

if (-not (Test-Path ".venv\Scripts\python.exe")) {
    throw "Thiếu .venv. Tạo môi trường bằng: python -m venv .venv"
}

Write-Host "Building frontend..."
npm.cmd run build

Write-Host "Starting backend..."
& ".venv\Scripts\python.exe" -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
