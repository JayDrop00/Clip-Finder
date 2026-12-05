$ErrorActionPreference = 'Stop'
$repoRoot = Split-Path -Parent $PSScriptRoot
$pythonEnv = Join-Path $repoRoot 'backend\.venv\Scripts\python.exe'
$webDir = Join-Path $repoRoot 'apps\desktop'
$webModules = Join-Path $webDir 'node_modules'

if (-not (Test-Path -LiteralPath $pythonEnv)) {
    $venvPath = Join-Path $repoRoot 'backend\.venv'
    if ($env:CLIPFINDER_PYTHON) { & $env:CLIPFINDER_PYTHON -m venv $venvPath }
    else { & python -m venv $venvPath }
    if ($LASTEXITCODE -ne 0) { throw 'Python 3.11+ is required.' }
}
if (-not (Test-Path -LiteralPath $webModules)) {
    & npm.cmd --prefix $webDir install
    if ($LASTEXITCODE -ne 0) { throw 'Frontend dependency installation failed.' }
}
& $pythonEnv -m pip show fastapi *> $null
if ($LASTEXITCODE -ne 0) {
    & $pythonEnv -m pip install -e (Join-Path $repoRoot 'backend')
    if ($LASTEXITCODE -ne 0) { throw 'Backend dependency installation failed.' }
}

$env:CLIPFINDER_HOST = '127.0.0.1'
$env:CLIPFINDER_PORT = '8765'
$env:CLIPFINDER_WEB_MODE = '1'
$env:VITE_API_BASE_URL = 'http://127.0.0.1:8765'

$extraBins = @(
    (Join-Path ([Environment]::GetFolderPath('LocalApplicationData')) 'ClipFinder\bin'),
    (Join-Path ([Environment]::GetFolderPath('LocalApplicationData')) 'Microsoft\WinGet\Links')
) | Where-Object { Test-Path -LiteralPath $_ }
if ($extraBins) {
    $env:PATH = ($extraBins -join ';') + ';' + $env:PATH
}

$existingApi = Get-NetTCPConnection -LocalPort 8765 -State Listen -ErrorAction SilentlyContinue
if ($existingApi) {
    foreach ($conn in $existingApi) {
        Stop-Process -Id $conn.OwningProcess -Force -ErrorAction SilentlyContinue
    }
    Start-Sleep -Milliseconds 400
}

$ollamaExe = Join-Path ([Environment]::GetFolderPath('LocalApplicationData')) 'Programs\Ollama\ollama.exe'
$ollamaListening = Get-NetTCPConnection -LocalPort 11434 -State Listen -ErrorAction SilentlyContinue
if (-not $ollamaListening -and (Test-Path -LiteralPath $ollamaExe)) {
    Write-Output 'Starting local Ollama server on http://127.0.0.1:11434 ...'
    Start-Process -FilePath $ollamaExe -ArgumentList 'serve' -WindowStyle Hidden
}

Write-Output 'Starting ClipFinder Studio API on http://127.0.0.1:8765 ...'
$backendProc = Start-Process -FilePath $pythonEnv -ArgumentList '-m', 'clipfinder.api.app' -WorkingDirectory (Join-Path $repoRoot 'backend') -PassThru -NoNewWindow

try {
    Write-Output 'Starting ClipFinder Studio Web UI on http://127.0.0.1:5173 ...'
    Start-Process 'http://127.0.0.1:5173'
    Push-Location $webDir
    try {
        & npm.cmd run dev -- --port 5173
    } finally {
        Pop-Location
    }
} finally {
    if ($backendProc -and -not $backendProc.HasExited) {
        Stop-Process -Id $backendProc.Id -Force -ErrorAction SilentlyContinue
    }
}
