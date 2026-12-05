$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

$binDir = Join-Path ([Environment]::GetFolderPath('LocalApplicationData')) 'ClipFinder\bin'
New-Item -ItemType Directory -Force -Path $binDir | Out-Null

$ffmpegExe = Join-Path $binDir 'ffmpeg.exe'
$ffprobeExe = Join-Path $binDir 'ffprobe.exe'

$wingetLink = Join-Path ([Environment]::GetFolderPath('LocalApplicationData')) 'Microsoft\WinGet\Links\ffmpeg.exe'
if (((Test-Path -LiteralPath $ffmpegExe) -and (Test-Path -LiteralPath $ffprobeExe)) -or (Test-Path -LiteralPath $wingetLink)) {
    Write-Output 'FFmpeg is already installed.'
    exit 0
}

if (Get-Command winget -ErrorAction SilentlyContinue) {
    Write-Output 'Installing FFmpeg Essentials via winget...'
    & winget install --id Gyan.FFmpeg.Essentials -e --silent --accept-package-agreements --accept-source-agreements
    if ($LASTEXITCODE -eq 0 -and (Test-Path -LiteralPath $wingetLink)) {
        Write-Output "Installed FFmpeg via winget at $wingetLink"
        exit 0
    }
}

$zipPath = Join-Path $env:TEMP 'clipfinder-ffmpeg-essentials.zip'
$extractDir = Join-Path $env:TEMP 'clipfinder-ffmpeg-extract'
$url = 'https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip'

Write-Output "Downloading portable FFmpeg (with libass) from $url..."
& curl.exe -L -s -S -o $zipPath $url
if ($LASTEXITCODE -ne 0) { throw 'Failed to download FFmpeg zip archive.' }

if (Test-Path -LiteralPath $extractDir) { Remove-Item -Recurse -Force -LiteralPath $extractDir }
Expand-Archive -Path $zipPath -DestinationPath $extractDir -Force

$foundFfmpeg = Get-ChildItem -Path $extractDir -Recurse -Filter 'ffmpeg.exe' | Select-Object -First 1
$foundFfprobe = Get-ChildItem -Path $extractDir -Recurse -Filter 'ffprobe.exe' | Select-Object -First 1
if (-not $foundFfmpeg -or -not $foundFfprobe) {
    throw 'Downloaded archive did not contain ffmpeg.exe and ffprobe.exe.'
}

Copy-Item -Force -LiteralPath $foundFfmpeg.FullName -Destination $ffmpegExe
Copy-Item -Force -LiteralPath $foundFfprobe.FullName -Destination $ffprobeExe
Remove-Item -Force -LiteralPath $zipPath -ErrorAction SilentlyContinue
Remove-Item -Recurse -Force -LiteralPath $extractDir -ErrorAction SilentlyContinue

Write-Output "Installed FFmpeg + FFprobe to $binDir"
