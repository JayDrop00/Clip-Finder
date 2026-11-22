$ErrorActionPreference = 'Stop'
$repoRoot = Split-Path -Parent $PSScriptRoot
$pythonEnv = Join-Path $repoRoot 'backend\.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $pythonEnv)) { throw 'Run npm.cmd run dev once to set up the local tool environments.' }
& $pythonEnv -m pyright (Join-Path $repoRoot 'backend\clipfinder')
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& npm.cmd --prefix (Join-Path $repoRoot 'apps\desktop') run typecheck
exit $LASTEXITCODE
