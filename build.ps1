# Builds dist\ChessScreenCoach.exe (single file, bundled Stockfish).
#   powershell -ExecutionPolicy Bypass -File build.ps1
#   powershell -ExecutionPolicy Bypass -File build.ps1 -Onedir
param([switch]$Onedir)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root

# The previous exe cannot be replaced while it is running.
Get-Process ChessScreenCoach -ErrorAction SilentlyContinue | Stop-Process -Force
Start-Sleep -Milliseconds 400

if (-not (Test-Path (Join-Path $root "engine\stockfish.exe"))) {
  Write-Host "engine\stockfish.exe missing - downloading it first..."
  & powershell -ExecutionPolicy Bypass -File (Join-Path $root "download_engine.ps1")
}

if (-not (Test-Path (Join-Path $root "assets\coach.ico"))) {
  python (Join-Path $root "assets\make_icon.py")
}

$mode = if ($Onedir) { "--onedir" } else { "--onefile" }

$args = @(
  "-m", "PyInstaller",
  "--noconfirm", "--clean", $mode, "--windowed",
  "--name", "ChessScreenCoach",
  "--icon", "assets\coach.ico",
  "--add-binary", "engine\stockfish.exe;engine",
  "--add-data", "presets;presets",
  "--add-data", "assets;assets",
  "--exclude-module", "tkinter",
  "--exclude-module", "PIL",
  "--exclude-module", "pyautogui",
  "--exclude-module", "matplotlib",
  "--exclude-module", "PySide6.QtQml",
  "--exclude-module", "PySide6.QtQuick",
  "--exclude-module", "PySide6.QtQuickWidgets",
  "--exclude-module", "PySide6.QtWebEngineCore",
  "--exclude-module", "PySide6.QtWebEngineWidgets",
  "--exclude-module", "PySide6.QtWebChannel",
  "--exclude-module", "PySide6.QtMultimedia",
  "--exclude-module", "PySide6.QtMultimediaWidgets",
  "--exclude-module", "PySide6.Qt3DCore",
  "--exclude-module", "PySide6.QtCharts",
  "--exclude-module", "PySide6.QtDataVisualization",
  "--exclude-module", "PySide6.QtPdf",
  "--exclude-module", "PySide6.QtPdfWidgets",
  "--exclude-module", "PySide6.QtSql",
  "--exclude-module", "PySide6.QtTest",
  "--exclude-module", "PySide6.QtSensors",
  "--exclude-module", "PySide6.QtSerialPort",
  "--exclude-module", "PySide6.QtOpenGL",
  "--exclude-module", "PySide6.QtOpenGLWidgets",
  "main.py"
)

Write-Host "Running: python $($args -join ' ')"
& python @args
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed with exit code $LASTEXITCODE" }

$exe = Join-Path $root "dist\ChessScreenCoach.exe"
if (-not (Test-Path $exe) -and -not $Onedir) { throw "Build finished but $exe is missing" }
Write-Host ""
Write-Host "Built: $exe"
Write-Host "Calibration is saved next to the exe in a 'calibration' folder."
