# release.ps1 — GitHub sürümüne yüklenecek tüm indirme dosyalarını dist\release\ altında üretir.
#
#   DropLink-Setup-<sürüm>.exe          Windows kurulum sihirbazı
#   DropLink-Windows-v<sürüm>.zip       Windows taşınabilir (kurulumsuz)
#   DropLink-Linux-v<sürüm>.tar.gz      Linux (install.sh / install-cachyos.sh)
#   DropLink-Linux-v<sürüm>.zip         Linux, zip biçiminde
#   SHA256SUMS.txt                      sağlama toplamları
#
# Linux arşivleri `git archive` ile son commit'ten üretilir (çalıştırma izinleri ve LF satır sonları korunur),
# bu yüzden önce değişiklikleri commit edin.
#
# Kullanım (proje kökünden):  .\packaging\release.ps1 -Version 1.0.0
param(
    [string]$Version = "1.0.0",
    [switch]$SkipBuild
)
$ErrorActionPreference = "Stop"

$root = Split-Path -Parent $PSScriptRoot
Push-Location $root
try {
    if (-not $SkipBuild) {
        & (Join-Path $PSScriptRoot "build.ps1") -Version $Version
    }
    $out = Join-Path $root "dist\release"
    if (Test-Path $out) { Remove-Item $out -Recurse -Force }
    New-Item -ItemType Directory -Force $out | Out-Null

    # Windows
    Copy-Item "dist\installer\DropLink-Setup-$Version.exe" $out
    $portable = Join-Path $root "dist\portable\DropLink-$Version"
    if (Test-Path (Split-Path $portable)) { Remove-Item (Split-Path $portable) -Recurse -Force }
    New-Item -ItemType Directory -Force $portable | Out-Null
    Copy-Item "dist\DropLink\*" $portable -Recurse
    Copy-Item README.md, LICENSE $portable
    Compress-Archive -Path $portable -DestinationPath (Join-Path $out "DropLink-Windows-v$Version.zip") -CompressionLevel Optimal

    # Linux (son commit'ten)
    $prefix = "DropLink-$Version/"
    git archive --format=tar.gz --prefix=$prefix -o (Join-Path $out "DropLink-Linux-v$Version.tar.gz") HEAD
    if ($LASTEXITCODE -ne 0) { throw "git archive (tar.gz) başarısız." }
    git archive --format=zip --prefix=$prefix -o (Join-Path $out "DropLink-Linux-v$Version.zip") HEAD
    if ($LASTEXITCODE -ne 0) { throw "git archive (zip) başarısız." }

    # Sağlama toplamları
    Get-ChildItem $out -File | Where-Object Name -ne "SHA256SUMS.txt" | Sort-Object Name | ForEach-Object {
        "{0}  {1}" -f (Get-FileHash $_.FullName -Algorithm SHA256).Hash.ToLower(), $_.Name
    } | Set-Content (Join-Path $out "SHA256SUMS.txt") -Encoding utf8NoBOM

    Get-ChildItem $out -File | ForEach-Object { "{0,-36} {1,8:N1} MB" -f $_.Name, ($_.Length / 1MB) }
}
finally {
    Pop-Location
}
