# Aftercut Pro - Windows PyInstaller & Inno Setup Build Script
# Run from PowerShell in the project root:
#   powershell -ExecutionPolicy Bypass -File .\build_windows.ps1

$ErrorActionPreference = "Stop"

Write-Host "==> Building Aftercut Pro (Windows x64 --onedir)..." -ForegroundColor Cyan

# Ensure build tools exist
python -m pip install --upgrade pip
python -m pip install pyinstaller google-genai

# Verify required bundled directories exist before packaging
$requiredDirs = @("frontend", "static", "core_engine", "viral_engine", "models", "tools", "assets", "bin", "demo")
foreach ($dir in $requiredDirs) {
    if (-not (Test-Path $dir)) {
        Write-Host "Creating missing directory: $dir" -ForegroundColor Yellow
        New-Item -ItemType Directory -Path $dir -Force | Out-Null
    }
}

New-Item -ItemType Directory -Path "assets\memes" -Force | Out-Null
New-Item -ItemType Directory -Path "assets\overlays" -Force | Out-Null

# Clean previous build outputs
Remove-Item -Recurse -Force -ErrorAction SilentlyContinue "build", "dist", "AftercutPro.spec"

# Build PyInstaller --onedir bundle
pyinstaller `
    --noconfirm `
    --clean `
    --onedir `
    --name "AftercutPro" `
    --icon "static\aftercut.png" `
    --add-data "frontend;frontend" `
    --add-data "static;static" `
    --add-data "models;models" `
    --add-data "tools;tools" `
    --add-data "assets;assets" `
    --add-data "bin;bin" `
    --add-data "demo;demo" `
    --hidden-import "core_engine.media_core" `
    --hidden-import "viral_engine.ai_brain" `
    --hidden-import "viral_engine.fx_and_memes" `
    --hidden-import "google.genai" `
    --hidden-import "google.genai.types" `
    app.py

Write-Host "==> PyInstaller bundle created at dist\AftercutPro\" -ForegroundColor Green

# Compile single Setup.exe if Inno Setup (ISCC) is installed
$iscc = Get-Command "ISCC.exe" -ErrorAction SilentlyContinue
if (-not $iscc) {
    $defaultIscc = "C:\Program Files (x86)\Inno Setup 6\ISCC.exe"
    if (Test-Path $defaultIscc) {
        $iscc = Get-Item $defaultIscc
    }
}

if ($iscc) {
    Write-Host "==> Compiling Aftercut-Pro-Setup.exe with Inno Setup..." -ForegroundColor Cyan
    & $iscc.FullName "installer.iss"
    Write-Host "==> Installer ready: dist\installer\Aftercut-Pro-Setup.exe" -ForegroundColor Green
} else {
    Write-Host "NOTE: Inno Setup 6 (ISCC.exe) not found. Install Inno Setup 6 and run: ISCC.exe installer.iss" -ForegroundColor Yellow
}
