# 构建独立单文件 exe：dist\XiaoboPet.exe（双击即可运行，无需安装 Python）
# 依赖：pip install pyinstaller
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Push-Location $root
try {
  python -m PyInstaller `
    --noconfirm `
    --clean `
    --onefile `
    --windowed `
    --name XiaoboPet `
    --icon "$root\assets\xiaobo.ico" `
    --add-data "$root\assets;assets" `
    --paths "$root" `
    --distpath "$root\dist" `
    --workpath "$root\build" `
    --specpath "$root\build" `
    "$root\xiaobo_pet.pyw"
  if ($LASTEXITCODE -ne 0) { throw "PyInstaller 失败：$LASTEXITCODE" }
  Get-Item "$root\dist\XiaoboPet.exe" | Select-Object FullName, Length, LastWriteTime
} finally {
  Pop-Location
}
