$ErrorActionPreference = 'Stop'
$repoRoot = Split-Path -Parent $PSScriptRoot
$pythonEnv = Join-Path $repoRoot 'backend\.venv\Scripts\python.exe'
$webModules = Join-Path $repoRoot 'apps\desktop\node_modules'

if (-not (Test-Path -LiteralPath $pythonEnv)) {
    $venvPath = Join-Path $repoRoot 'backend\.venv'
    if ($env:CLIPFINDER_PYTHON) { & $env:CLIPFINDER_PYTHON -m venv $venvPath }
    elseif (Get-Command py -ErrorAction SilentlyContinue) { & py -3.11 -m venv $venvPath }
    else { & python -m venv $venvPath }
    if ($LASTEXITCODE -ne 0) { throw 'Python 3.11+ is required. Install it, then run npm run dev again.' }
}
if (-not (Test-Path -LiteralPath $webModules)) {
    & npm.cmd --prefix (Join-Path $repoRoot 'apps\desktop') install
    if ($LASTEXITCODE -ne 0) { throw 'Frontend dependency installation failed.' }
}
& $pythonEnv -m pip show fastapi *> $null
if ($LASTEXITCODE -ne 0) {
    $backendSpec = (Join-Path $repoRoot 'backend') + '[dev]'
    & $pythonEnv -m pip install -e $backendSpec
    if ($LASTEXITCODE -ne 0) { throw 'Backend dependency installation failed.' }
}
$env:CLIPFINDER_PYTHON = $pythonEnv
Push-Location (Join-Path $repoRoot 'apps\desktop')
try { & npm.cmd run tauri -- dev; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE } }
finally { Pop-Location }
