# Aftercut Pro - Windows PyInstaller & Inno Setup Build Script
# Run from PowerShell in the project root:
#   powershell -ExecutionPolicy Bypass -File .\build_windows.ps1

$ErrorActionPreference = "Stop"

Write-Host "==> Building Aftercut Pro (Windows x64 --onedir)..." -ForegroundColor Cyan

# Ensure build tools exist (skip pip network calls when already installed)
python -m PyInstaller --version *> $null
if ($LASTEXITCODE -ne 0) {
    python -m pip install pyinstaller
}
python -c "import PIL" *> $null
if ($LASTEXITCODE -ne 0) {
    python -m pip install pillow
}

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

# Convert PNG icon to Windows .ico if available (PyInstaller on Windows requires .ico)
$iconArg = @()
if (Test-Path "static\aftercut.png") {
    $icoPath = "static\aftercut.ico"
    python -c "from PIL import Image; img = Image.open(r'static\aftercut.png').convert('RGBA'); img.save(r'static\aftercut.ico', sizes=[(16,16),(32,32),(48,48),(64,64),(128,128),(256,256)])"
    if (Test-Path $icoPath) {
        $iconArg = @("--icon", $icoPath)
    }
}

# Clean previous build outputs
Remove-Item -Recurs -Force -ErrorAction SilentlyContinue "build", "dist", "AftercutPro.spec"

# Build PyInstaller --onedir bundle (windowed desktop mode launches Edge/Chrome --app automatically)
pyinstaller `
    --noconfirm `
    --clean `
    --onedir `
    --name "AftercutPro" `
    @iconArg `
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
    --hidden-import "viral_engine.ass_styler" `
    app.py

Write-Host "==> PyInstaller bundle created at dist\AftercutPro\" -ForegroundColor Green

# Create portable downloadable ZIP (using Python zipfile to avoid PowerShell Write-Progress issues)
$zipPath = "dist\Aftercut-Pro-Windows-x64.zip"
Remove-Item -Force -ErrorAction SilentlyContinue $zipPath
Write-Host "==> Creating portable ZIP at $zipPath..." -ForegroundColor Cyan
python -c "import os, zipfile; src = r'dist\AftercutPro'; dst = r'dist\Aftercut-Pro-Windows-x64.zip'; zf = zipfile.ZipFile(dst, 'w', zipfile.ZIP_DEFLATED); [zf.write(os.path.join(r, f), os.path.relpath(os.path.join(r, f), r'dist')) for r, _, fs in os.walk(src) for f in fs]; zf.close(); print(f'ZIP size: {os.path.getsize(dst) / (1024*1024):.1f} MB')"
Write-Host "==> Portable ZIP ready: $zipPath" -ForegroundColor Green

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
