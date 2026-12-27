# 构建便携目录版 exe：dist\XiaoboPet\XiaoboPet.exe 及 dist\XiaoboPet-win64.zip
# 使用 --onedir 避免每次启动向 %TEMP% 解包 150MB+ 资源与异常退出残留垃圾
# 依赖：pip install pyinstaller
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Push-Location $root
try {
  python -B tools/audit_assets.py --prepare
  if ($LASTEXITCODE -ne 0) { throw "动画资源校验失败" }
  python -m PyInstaller `
    --noconfirm `
    --clean `
    --onedir `
    --windowed `
    --name XiaoboPet `
    --icon "$root\assets\xiaobo.ico" `
    --add-data "$root\build\optimized\assets;assets" `
    --paths "$root" `
    --distpath "$root\dist" `
    --workpath "$root\build" `
    --specpath "$root\build" `
    "$root\xiaobo_pet.pyw"
  if ($LASTEXITCODE -ne 0) { throw "PyInstaller 失败：$LASTEXITCODE" }

  $outDir = "$root\dist\XiaoboPet"
  $zipPath = "$root\dist\XiaoboPet-win64.zip"
  if (Test-Path $zipPath) { Remove-Item $zipPath -Force }
  Compress-Archive -Path "$outDir\*" -DestinationPath $zipPath -CompressionLevel Fastest

  Get-Item "$outDir\XiaoboPet.exe", $zipPath | Select-Object FullName, Length, LastWriteTime
} finally {
  Pop-Location
}
