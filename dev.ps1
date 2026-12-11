#!/usr/bin/env pwsh
# One-shot launcher: makes sure the engine and app are installed, checks the
# environment, then starts the desktop app.
$ErrorActionPreference = 'Stop'

$root = $PSScriptRoot
$venv = Join-Path $root '.venv'
$python = Join-Path $venv 'Scripts\python.exe'

if (-not (Test-Path $python)) {
    Write-Host 'Creating Python environment...'
    python -m venv $venv
    & $python -m pip install --quiet --upgrade pip
    & $python -m pip install --quiet -e ($root + '[dev,ffmpeg]')
}

Write-Host 'Checking engine...'
& $python -m syncflow doctor

Push-Location (Join-Path $root 'app')
try {
    if (-not (Test-Path 'node_modules')) {
        Write-Host 'Installing app dependencies...'
        npm install
    }
    npm run start
}
finally {
    Pop-Location
}
