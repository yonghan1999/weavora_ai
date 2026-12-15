#Requires -Version 7.0
# 组织者专用。仅向本轮试用的受限聊天服务建立 Quick Tunnel，不修改防火墙或系统服务。
param(
    [Parameter(Mandatory)][string]$SessionDirectory,
    [Parameter(Mandatory)][ValidateRange(1, 2147483647)][int]$ServerPid,
    [Parameter(Mandatory)][string]$TemplatePath
)
$ErrorActionPreference = 'Stop'

function Test-TrialReady([string]$Origin, [string]$Expected) {
    $handler = [Net.Http.HttpClientHandler]::new()
    $handler.AllowAutoRedirect = $false
    $handler.UseCookies = $false
    if ($Origin -eq 'http://127.0.0.1:18848') { $handler.UseProxy = $false }
    $client = [Net.Http.HttpClient]::new($handler)
    $client.Timeout = [TimeSpan]::FromSeconds(5)
    $client.MaxResponseContentBufferSize = 256
    try {
        $response = $client.GetAsync("$Origin/trial-ready").GetAwaiter().GetResult()
        try {
            return $response.StatusCode -eq 200 -and $response.Content.ReadAsStringAsync().GetAwaiter().GetResult().Trim() -ceq $Expected
        } finally { $response.Dispose() }
    } catch { return $false }
    finally { $client.Dispose() }
}

function Get-QuickTunnelTool {
    $tools = Join-Path $PSScriptRoot 'target\tools'
    $exe = Join-Path $tools 'cloudflared-2026.12.0.exe'
    $url = 'https://github.com/cloudflare/cloudflared/releases/download/2026.12.0/cloudflared-windows-amd64.exe'
    $sha = 'd0e5ea55d46d0d28e5b55029f5a960b08751594634eb75e43652aeeb0082bcba'
    foreach ($dir in (Join-Path $PSScriptRoot 'target'), $tools) {
        $item = [IO.Directory]::CreateDirectory($dir)
        if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw '下载目录不得重定向。' }
    }
    if (!(Test-Path -LiteralPath $exe)) {
        Write-Host '正在下载 Cloudflare 官方 cloudflared 2026.12.0 并校验 SHA-256。'
        $part = Join-Path $tools ([guid]::NewGuid().ToString('N') + '.download')
        try {
            Invoke-WebRequest -Uri $url -OutFile $part -TimeoutSec 180
            if ((Get-FileHash -LiteralPath $part -Algorithm SHA256).Hash -ne $sha) { throw '隧道工具下载内容与预期不符，未启动。' }
            [IO.File]::Move($part, $exe)
        } finally { if ([IO.File]::Exists($part)) { [IO.File]::Delete($part) } }
    }
    if (((Get-Item -LiteralPath $exe -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) -or
            (Get-FileHash -LiteralPath $exe -Algorithm SHA256).Hash -ne $sha) {
        throw '缓存隧道工具与预期不符，未启动或覆盖。'
    }
    return $exe
}

if (!$IsWindows -or [Console]::IsInputRedirected) { throw '请在 Windows 的交互式 PowerShell 7 终端运行。' }
if (![IO.Path]::IsPathFullyQualified($SessionDirectory) -or !(Test-Path -LiteralPath $SessionDirectory -PathType Container)) {
    throw '需要本轮独立私有目录的绝对路径。'
}
foreach ($folder in "$HOME\.cloudflared", "$HOME\.cloudflare-warp", "$HOME\cloudflare-warp", "$env:ProgramData\cloudflared", "$PSScriptRoot\.cloudflared", "$SessionDirectory\.cloudflared", $SessionDirectory) {
    foreach ($conf in 'config.yml','config.yaml') {
        if (Test-Path -LiteralPath (Join-Path $folder $conf)) { throw '检测到现有隧道配置。请换用无配置的 Windows 用户，勿删除已有配置。' }
    }
}
if (Get-ChildItem Env: | Where-Object Name -match '^(TUNNEL_|CLOUDFLARE_TUNNEL_)') { throw '当前环境已配置隧道变量，请用独立的干净终端启动。' }
$ready = [IO.File]::ReadAllText((Join-Path $SessionDirectory 'ready.txt')).Trim()
if ($ready -cnotmatch '^[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}$') { throw '本轮服务标识无效。' }
$templateBytes = [IO.File]::ReadAllBytes($TemplatePath)
$template = [Text.Encoding]::ASCII.GetString($templateBytes)
if (($templateBytes -gt 127) -or [regex]::Matches($template,'__TRIAL_ORIGIN__').Count -ne 1) { throw '玩家启动模板无效。' }
$launcher = Join-Path $SessionDirectory 'Join-Chat.cmd'
if (Test-Path -LiteralPath $launcher) { throw '本轮已有玩家启动文件，请使用新试用目录。' }
$localOrigin = 'http://127.0.0.1:18848'
$server = [Diagnostics.Process]::GetProcessById($ServerPid)
$process = [Diagnostics.Process]::new()
$started = $false
try {
    $null = $server.Handle
    if ($server.HasExited -or !(Test-TrialReady $localOrigin $ready)) { throw '本次聊天服务尚未就绪，未启用隧道。' }
    $start = $process.StartInfo
    $start.FileName = Get-QuickTunnelTool
    $start.WorkingDirectory = $SessionDirectory
    $start.UseShellExecute = $false
    $start.CreateNoWindow = $true
    $start.RedirectStandardError = $start.RedirectStandardOutput = $true
    # 不继承账号令牌、密码、隧道凭据或本机代理设置。
    $start.Environment.Clear()
    foreach ($name in 'SystemRoot','SystemDrive','WINDIR','COMPUTERNAME') {
        $start.Environment[$name] = [Environment]::GetEnvironmentVariable($name)
    }
    foreach ($name in 'TEMP','TMP','HOME','USERPROFILE','APPDATA','LOCALAPPDATA') { $start.Environment[$name] = $SessionDirectory }
    foreach ($arg in 'tunnel','--no-autoupdate','--metrics','127.0.0.1:0','--url',$localOrigin) { $start.ArgumentList.Add($arg) }
    if ($server.HasExited -or !(Test-TrialReady $localOrigin $ready)) { throw '本次服务已停止或发生变化。' }
    Write-Host '准备建立临时公网 HTTPS 入口。Cloudflare 将转发测试流量。仅使用本轮试用数据。按 Q 可结束。'
    $started = $process.Start()
    if (!$started) { throw '隧道启动失败。' }
    $timer = [Diagnostics.Stopwatch]::StartNew()
    $origin = $null
    $published = $false
    $nextCheck = 0
    # 只从内存中提取地址，不把进程输出中的凭据写入终端或磁盘。
    $streams = @($process.StandardOutput, $process.StandardError)
    $pending = @($streams[0].ReadLineAsync(), $streams[1].ReadLineAsync())
    while ($timer.Elapsed.TotalHours -lt 2) {
        if ($server.HasExited) { throw '聊天服务已停止。' }
        if ($process.HasExited) { throw '隧道进程退出。请检查是否允许 Quick Tunnel 和出站 7844 连接。' }
        if ([Console]::KeyAvailable -and [Console]::ReadKey($true).Key -eq [ConsoleKey]::Q) { break }
        foreach ($i in 0,1) {
            for ($n = 0; $n -lt 64 -and $pending[$i] -and $pending[$i].IsCompleted; $n++) {
                $line = $pending[$i].GetAwaiter().GetResult()
                if ($null -eq $line) { $pending[$i] = $null; break }
                $pending[$i] = $streams[$i].ReadLineAsync()
                if (!$origin -and $line -cmatch '(?:^|\s)(https://[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.trycloudflare\.com)(?=\s|$)') { $origin = $Matches[1] }
            }
        }
        if (!$published -and $timer.Elapsed.TotalSeconds -gt 120) { throw '两分钟内未能核对公网地址和本轮服务。未生成启动文件。' }
        if (!$published -and $origin -and $timer.Elapsed.TotalSeconds -ge $nextCheck) {
            if (Test-TrialReady $origin $ready) {
                if ($server.HasExited -or $process.HasExited -or !(Test-TrialReady $localOrigin $ready)) { throw '本轮服务已变更。' }
                $output = [Text.Encoding]::ASCII.GetBytes($template.Replace('__TRIAL_ORIGIN__', $origin))
                $file = [IO.File]::Open($launcher, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write, [IO.FileShare]::None)
                try { $file.Write($output, 0, $output.Length) } finally { $file.Dispose() }
                $published = $true
                Write-Host "临时聊天服务已核对。玩家启动文件为 $launcher"
                Write-Host '只发这一个 Join-Chat.cmd 和测试安装包。账号密码逐人私发，请勿分享工作目录。'
                Write-Host '玩家安装后先彻底退出织界，再运行 Join-Chat.cmd。保持本窗口开启。按 Q 结束，最长两小时。'
            }
            $nextCheck = $timer.Elapsed.TotalSeconds + 3
        }
        Start-Sleep -Milliseconds 250
    }
} finally {
    try {
        if ($started -and !$process.HasExited) {
            $process.Kill()
            if (!$process.WaitForExit(7000)) { throw '未能确认本轮隧道已关闭，请检查云隧道进程。' }
        }
        if ($started) { Write-Host '本轮临时隧道已关闭，请停用本轮 Join-Chat.cmd。' }
    } finally {
        $process.Dispose()
        $server.Dispose()
    }
}
