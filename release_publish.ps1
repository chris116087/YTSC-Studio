# YTSC Studio 一鍵打包並發佈至 GitHub Releases 腳本
# 用法：修改 config.py 的 APP_VERSION（例如 "1.1"）後，執行：
#   powershell -ExecutionPolicy Bypass -File .\release_publish.ps1 -Notes "本次更新內容..."
param(
    [string]$Notes = "",
    [switch]$SkipBuild
)

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

# 1. 從 config.py 讀取目前版本號
$verMatch = Select-String -Path ".\config.py" -Pattern 'APP_VERSION\s*=\s*"([^"]+)"' | Select-Object -First 1
if (-not $verMatch) { throw "找不到 config.py 中的 APP_VERSION" }
$ver = $verMatch.Matches[0].Groups[1].Value
$tag = "v$ver"
$zipName = "YTSC-Studio-$tag.zip"
$distDir = Join-Path $PSScriptRoot "dist\YTSC Studio"
$zipPath = Join-Path $PSScriptRoot "dist\$zipName"

Write-Host "=== 準備發佈 YTSC Studio $tag ===" -ForegroundColor Cyan

# 2. PyInstaller 打包固定檔名 YTSC Studio.exe
if (-not $SkipBuild) {
    python -m PyInstaller --noconfirm --clean "YTSC Studio.spec"
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller 打包失敗" }
}

if (-not (Test-Path (Join-Path $distDir "YTSC Studio.exe"))) {
    throw "找不到 $distDir\YTSC Studio.exe"
}

# 3. 補入可攜式 ffmpeg.exe（供 BGM 串流與歌回 YouTube 下載使用；bgm_player 無 ffprobe 時會自動以 ffmpeg -i 讀取長度，省下 70+ MB 壓縮體積）
$ffSrc = "C:\Users\chris\scoop\apps\ffmpeg\current\bin\ffmpeg.exe"
if (-not (Test-Path $ffSrc)) {
    $cmdFf = Get-Command ffmpeg -ErrorAction SilentlyContinue
    if ($cmdFf) { $ffSrc = $cmdFf.Source }
}
if ($ffSrc -and (Test-Path $ffSrc)) {
    $binDir = Join-Path $distDir "bin"
    New-Item -ItemType Directory -Force -Path $binDir | Out-Null
    Copy-Item -Force $ffSrc (Join-Path $binDir "ffmpeg.exe")
    Write-Host "已附帶可攜式 ffmpeg.exe 到 dist\YTSC Studio\bin" -ForegroundColor Green
}

# 4. 確保打包資料夾內不含任何使用者私密資料
foreach ($bad in @("config.json","audience.db","revenue_data.json","cards_data.json","crash.log","backups","music_library","emotes_cache")) {
    $bp = Join-Path $distDir $bad
    if (Test-Path $bp) { Remove-Item -Recurse -Force $bp }
}

# 5. 壓縮成 YTSC-Studio-vX.X.zip（使用 Python zipfile 確保支援 >2GB 與跨平台 UTF-8 檔名）
if (Test-Path $zipPath) { Remove-Item -Force $zipPath }
python -c "import os, zipfile; src=r'$distDir'; dst=r'$zipPath'; zf=zipfile.ZipFile(dst, 'w', zipfile.ZIP_DEFLATED, compresslevel=6); [zf.write(os.path.join(r,f), os.path.relpath(os.path.join(r,f), os.path.dirname(src))) for r,_,fs in os.walk(src) for f in fs]; zf.close(); print('ZIP_MB=', round(os.path.getsize(dst)/1048576, 1))"
if ($LASTEXITCODE -ne 0) { throw "壓縮 ZIP 失敗" }

# 6. 發佈至 GitHub Releases（先建 Release 再上傳 ZIP 並附 3 次自動重試，抗網路波動）
$gh = "C:\Program Files\GitHub CLI\gh.exe"
if (-not (Test-Path $gh)) { $gh = "gh" }
if (-not $Notes) {
    $Notes = "YTSC Studio $tag 正式發行版。`n`n- 固定執行檔名稱 YTSC Studio.exe（OBS 視窗擷取免重設）`n- 支援軟體內一鍵自動更新，更新過程 100% 保留個人設定、觀眾資料與歌庫。"
}

$notesFile = Join-Path $env:TEMP "ytsc_release_notes_$ver.md"
Set-Content -Path $notesFile -Value $Notes -Encoding UTF8

# 若已有同版號舊 Release 則直接沿用，否則建立新 Release（不含附件，秒完成）
$prevEap = $ErrorActionPreference
$ErrorActionPreference = "Continue"
& $gh release view $tag *> $null
$relExists = ($LASTEXITCODE -eq 0)
if (-not $relExists) {
    & $gh release create $tag --title "YTSC Studio $tag" --notes-file $notesFile --latest
    $createCode = $LASTEXITCODE
    $ErrorActionPreference = $prevEap
    if ($createCode -ne 0) { throw "建立 GitHub Release $tag 失敗" }
} else {
    & $gh release edit $tag --title "YTSC Studio $tag" --notes-file $notesFile --draft=false --latest
    $ErrorActionPreference = $prevEap
}
Remove-Item -Force $notesFile -ErrorAction SilentlyContinue

$uploaded = $false
$ErrorActionPreference = "Continue"
for ($attempt = 1; $attempt -le 3; $attempt++) {
    Write-Host "正在上傳 $zipName 至 GitHub Release $tag（第 $attempt/3 次）..." -ForegroundColor Cyan
    & $gh release upload $tag $zipPath --clobber
    if ($LASTEXITCODE -eq 0) {
        $uploaded = $true
        break
    }
    Write-Host "上傳遇到暫時性中斷，3 秒後自動重試..." -ForegroundColor Yellow
    Start-Sleep -Seconds 3
}
$ErrorActionPreference = $prevEap
if (-not $uploaded) { throw "GitHub Release ZIP 上傳失敗（已重試 3 次）" }
Write-Host "=== 已成功發佈 YTSC Studio $tag 至 GitHub Releases！ ===" -ForegroundColor Green
