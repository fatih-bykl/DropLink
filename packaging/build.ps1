# build.ps1 — DropLink Windows kurulum dosyasını (DropLink-Setup-<sürüm>.exe) üretir.
#
# Gerekenler:
#   - Proje kökünde .venv (py -3.13 -m venv .venv; .venv\Scripts\pip install -r requirements.txt)
#   - Inno Setup 6 veya 7 (https://jrsoftware.org/isinfo.php)
#
# Kullanım (proje kökünden):
#   .\packaging\build.ps1
#   .\packaging\build.ps1 -Version 1.2.0
param(
    [string]$Version = "1.0.0"
)
$ErrorActionPreference = "Stop"

$root = Split-Path -Parent $PSScriptRoot
$py = Join-Path $root ".venv\Scripts\python.exe"
if (-not (Test-Path $py)) { throw ".venv bulunamadı: $py" }

Push-Location $root
try {
    & $py -m pip install --quiet --disable-pip-version-check pyinstaller
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller kurulamadı." }

    # 1) Simge
    & $py packaging\make_icon.py packaging\droplink.ico
    if ($LASTEXITCODE -ne 0) { throw "Simge üretilemedi." }

    # 2) Uygulama klasörü: dist\DropLink\DropLink.exe
    & $py -m PyInstaller main.py `
        --name DropLink `
        --windowed `
        --onedir `
        --noconfirm `
        --clean `
        --icon (Join-Path $root "packaging\droplink.ico") `
        --collect-submodules zeroconf `
        --distpath dist `
        --workpath build\pyinstaller `
        --specpath build
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller derlemesi başarısız." }

    # 3) Kurulum dosyası: dist\installer\DropLink-Setup-<sürüm>.exe
    $iscc = @(
        (Get-Command iscc.exe -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source),
        "$env:ProgramFiles\Inno Setup 7\ISCC.exe",
        "${env:ProgramFiles(x86)}\Inno Setup 7\ISCC.exe",
        "$env:LOCALAPPDATA\Programs\Inno Setup 7\ISCC.exe",
        "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
        "$env:ProgramFiles\Inno Setup 6\ISCC.exe",
        "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe"
    ) | Where-Object { $_ -and (Test-Path $_) } | Select-Object -First 1
    if (-not $iscc) { throw "Inno Setup (ISCC.exe) bulunamadı. https://jrsoftware.org/isdl.php" }

    & $iscc "/DAppVersion=$Version" packaging\droplink.iss
    if ($LASTEXITCODE -ne 0) { throw "Inno Setup derlemesi başarısız." }

    Get-ChildItem dist\installer\*.exe | ForEach-Object { "Kurulum dosyası: $($_.FullName)" }
}
finally {
    Pop-Location
}
