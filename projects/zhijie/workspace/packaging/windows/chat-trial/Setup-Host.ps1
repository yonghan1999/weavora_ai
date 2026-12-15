#Requires -Version 5.1
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

function Test-Jdk25([string]$Directory) {
    return ($Directory -match '^[A-Za-z]:\\' -and
        (Test-Path -LiteralPath "$Directory\bin\java.exe" -PathType Leaf) -and
        (Test-Path -LiteralPath "$Directory\bin\javac.exe" -PathType Leaf) -and
        (Test-Path -LiteralPath "$Directory\release" -PathType Leaf) -and
        (Select-String -LiteralPath "$Directory\release" -Pattern '^JAVA_VERSION="25[.+\-"]' -Quiet) -and
        (Select-String -LiteralPath "$Directory\release" -Pattern '^OS_ARCH="(amd64|x86_64)"' -Quiet))
}

function Assert-LocalPath([string]$Path) {
    if ((Get-Item -LiteralPath $Path -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) {
        throw "不使用重定向的目录或文件：$Path"
    }
}

# 仅缓存官方原始压缩包。每次都核对摘要，解压到本轮新目录，不运行残留文件。
function Expand-PortableTool([string]$Name, [string]$Url, [string]$Sha256) {
    $zip = Join-Path $cache "$Name.zip"
    if (!(Test-Path -LiteralPath $zip)) {
        Write-Host "首次准备 $Name，正在从 GitHub 官方发布页下载，请稍候。"
        $part = Join-Path $session "$Name.part"
        Invoke-WebRequest -UseBasicParsing -Uri $Url -OutFile $part -TimeoutSec 1200
        if ((Get-FileHash -LiteralPath $part -Algorithm SHA256).Hash -ne $Sha256) {
            throw "$Name 下载校验未通过，未解压。"
        }
        [IO.File]::Move($part, $zip)
    } else {
        Assert-LocalPath $zip
        if ((Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash -ne $Sha256) {
            throw "$Name 本地压缩包校验未通过，未覆盖。请使用新的解压目录。"
        }
    }
    $folder = Join-Path $session $Name
    Write-Host "正在解压已校验的 $Name。"
    [IO.Compression.ZipFile]::ExtractToDirectory($zip, $folder)
    return $folder
}

if ($env:OS -ne 'Windows_NT' -or $env:PROCESSOR_ARCHITECTURE -ne 'AMD64' -or
        ![Environment]::Is64BitProcess -or [Console]::IsInputRedirected) {
    throw '请在 Windows 10/11 x64 上双击 Launch-Host.cmd。'
}
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
if ([Security.Principal.WindowsPrincipal]::new($identity).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw '请以普通用户身份启动，勿使用管理员权限。'
}
if ($PSScriptRoot.Length -gt 48 -or $PSScriptRoot -notmatch '^[Dd]:\\[A-Za-z0-9_.-]+(?:\\[A-Za-z0-9_.-]+)*$' -or
        [IO.DriveInfo]::new('D').DriveType -ne [IO.DriveType]::Fixed) {
    throw '请完整解压到本机 D 盘的短英文目录（如 D:\wv），路径不含空格。'
}
for ($dir = Get-Item -LiteralPath $PSScriptRoot; $dir; $dir = $dir.Parent) {
    Assert-LocalPath $dir.FullName
}
$start = Join-Path $PSScriptRoot 'Start-Chat.ps1'
Assert-LocalPath $start
$ps7 = if ($PSVersionTable.PSVersion.Major -eq 7) { "$PSHOME\pwsh.exe" } else { "$env:ProgramFiles\PowerShell\7\pwsh.exe" }
$jdk = $env:JAVA_HOME
$needPs = !(Test-Path -LiteralPath $ps7 -PathType Leaf)
$needJdk = !(Test-Jdk25 $jdk)

Write-Host '组织者专用：即将启动临时文字聊天服务，并通过 Cloudflare Quick Tunnel 开放公网 HTTPS 入口。'
Write-Host '任何拿到网址的人都能访问登录入口。仅向对应玩家私发各自的登录资料，勿分享完整目录。'
Write-Host '首次运行需要联网准备依赖与隧道工具。缺少的便携工具仅下载到本目录 target，不安装、不更改系统配置。'
if ($needPs) { Write-Host '需要便携 PowerShell 7.7.1。' }
if ($needJdk) { Write-Host '需要便携 Temurin JDK 25。' }
Write-Host '启动后保留窗口，按 Q 关闭隧道和服务。'
if ((Read-Host '确认允许以上下载并临时对外开放？输入 YES 继续，直接回车取消') -cne 'YES') {
    Write-Host '已取消，未启动。'
    exit 0
}

$session = $null
try {
    if ($needPs -or $needJdk) {
        $cache = Join-Path $PSScriptRoot 'target\portable'
        foreach ($path in (Join-Path $PSScriptRoot 'target'), $cache) {
            [void][IO.Directory]::CreateDirectory($path)
            Assert-LocalPath $path
        }
        $session = (New-Item -Path (Join-Path $cache ([IO.Path]::GetRandomFileName())) -ItemType Directory).FullName
        $env:TEMP = $env:TMP = $env:TMPDIR = $session
        if ($PSVersionTable.PSVersion.Major -eq 5) {
            [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        }
        Add-Type -AssemblyName System.IO.Compression.FileSystem
    }
    if ($needPs) {
        $folder = Expand-PortableTool 'ps-7.7.1' 'https://github.com/PowerShell/PowerShell/releases/download/v7.7.1/PowerShell-7.7.1-win-x64.zip' '8f4c3878c8da9a5a599c23294fd585ab3c4269a4ec140cf18b7904cdca132a48'
        $ps7 = Join-Path $folder 'pwsh.exe'
    }
    if ($needJdk) {
        $folder = Expand-PortableTool 'jdk-25.0.5.1-2' 'https://github.com/adoptium/temurin25-binaries/releases/download/jdk-25.0.5.1%2B2/OpenJDK25U-jdk_x64_windows_hotspot_25.0.5.1_2.zip' '849d380ab0a64d9098e7d3a2de28beb73841c3b255c8284f019ccd8748c5eb5b'
        $jdks = @(Get-ChildItem -LiteralPath $folder -Directory | Where-Object { Test-Jdk25 $_.FullName })
        if ($jdks.Count -ne 1) { throw '未能识别下载包中的 JDK 25。' }
        $jdk = $jdks[0].FullName
    }
    & $ps7 -NoLogo -NoProfile -File $start -JavaHome $jdk
    if ($LASTEXITCODE -ne 0) { throw '聊天服务未正常结束，请检查上方提示。' }
} finally {
    if ($session) {
        try { [IO.Directory]::Delete($session, $true) }
        catch { Write-Warning "请在服务停止后检查本轮临时目录：$session" }
    }
}
