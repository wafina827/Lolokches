# Downloads the official Stockfish build used by the coach.
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$engineDir = Join-Path $root "engine"
New-Item -ItemType Directory -Force -Path $engineDir | Out-Null
$zip = Join-Path $engineDir "stockfish.zip"
$url = "https://github.com/official-stockfish/Stockfish/releases/download/sf_19/stockfish-windows-x86-64-universal.zip"

Write-Host "Downloading Stockfish from $url"
Invoke-WebRequest -Uri $url -OutFile $zip
Expand-Archive -Path $zip -DestinationPath (Join-Path $engineDir "unpacked") -Force
$exe = Get-ChildItem -Path (Join-Path $engineDir "unpacked") -Filter "stockfish*.exe" -Recurse |
  Select-Object -First 1
Copy-Item $exe.FullName (Join-Path $engineDir "stockfish.exe") -Force
Remove-Item $zip -Force
Remove-Item (Join-Path $engineDir "unpacked") -Recurse -Force
Write-Host "Stockfish ready: $engineDir\stockfish.exe"
