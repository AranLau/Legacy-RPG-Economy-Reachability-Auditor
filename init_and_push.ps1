param(
    [Parameter(Mandatory=$false)]
    [string]$RemoteUrl = "",
    [string]$TargetDir = "D:\game-economy-reachability-auditor"
)

$ErrorActionPreference = "Stop"
Write-Host "=== FFO GearTree Forensics · GitHub 一键发布脚本 ===" -ForegroundColor Cyan

# 1. Check / Install Git if missing (fresh Windows install)
if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
    Write-Host "[1/4] 检测到当前系统尚未安装 Git，正在通过 winget 安装 Git.Git ..." -ForegroundColor Yellow
    winget install --id Git.Git -e --source winget --accept-package-agreements --accept-source-agreements
    $env:Path = [System.Environment]::GetEnvironmentVariable("Path","Machine") + ";" + [System.Environment]::GetEnvironmentVariable("Path","User")
}

# 2. Copy clean repo to TargetDir
$SourceDir = $PSScriptRoot
if ($SourceDir -ne $TargetDir) {
    Write-Host "[2/4] 复制脱敏仓库文件到 $TargetDir ..." -ForegroundColor Green
    New-Item -ItemType Directory -Force -Path $TargetDir | Out-Null
    Copy-Item -Path (Join-Path $SourceDir "*") -Destination $TargetDir -Recurse -Force
    Copy-Item -Path (Join-Path $SourceDir ".gitignore") -Destination $TargetDir -Force
}

Set-Location $TargetDir

# 3. Initialize Git & Commit
Write-Host "[3/4] 初始化 Git 仓库并生成首笔 Commit ..." -ForegroundColor Green
if (-not (Test-Path (Join-Path $TargetDir ".git"))) {
    git init -b main
}
if (-not (git config user.name)) {
    $uname = Read-Host "请输入 Git 用户名 (例如你的 GitHub ID)"
    git config user.name $uname
}
if (-not (git config user.email)) {
    $uemail = Read-Host "请输入 Git 邮箱 (可用 <你的ID>@users.noreply.github.com)"
    git config user.email $uemail
}

git add .
git status
git commit -m "feat: initial release of FFO 6.0 reachability graph auditor & deadlock forensics"

# 4. Push to remote
if (-not $RemoteUrl) {
    Write-Host ""
    Write-Host "请在浏览器打开 https://github.com/new 新建一个空仓库（不要勾选 README/License），然后粘贴仓库地址：" -ForegroundColor Cyan
    $RemoteUrl = Read-Host "GitHub 仓库 URL (如 https://github.com/你的名字/game-economy-reachability-auditor.git)"
}

if ($RemoteUrl) {
    Write-Host "[4/4] 正在推送至 $RemoteUrl ..." -ForegroundColor Green
    git remote remove origin 2>$null
    git remote add origin $RemoteUrl
    git branch -M main
    git push -u origin main
    Write-Host "🎉 推送完成！仓库已上线：$RemoteUrl" -ForegroundColor Cyan
}
