$ErrorActionPreference = 'Stop'
Push-Location $PSScriptRoot
try {
    python -m pip check
    if ($LASTEXITCODE) { throw 'Dependency check failed' }
    python -m PyInstaller --noconfirm --clean --onedir --windowed --name PRISMORA --icon candidate/v23/assets/app.ico --add-data "candidate/v23/assets;assets" --collect-all pillow_heif --hidden-import send2trash.win.modern candidate/v23/main.py
    if ($LASTEXITCODE) { throw 'PyInstaller failed' }
} finally {
    Pop-Location
}
