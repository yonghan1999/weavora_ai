#Requires -Version 7.0
param([string]$JavaHome = $env:JAVA_HOME, [switch]$LocalOnly, [switch]$SelfTest)
$ErrorActionPreference = 'Stop'
if (!$IsWindows -or ![Environment]::Is64BitProcess -or (!$SelfTest -and [Console]::IsInputRedirected)) { throw '此入口用于 Windows x64。' }
if (!$JavaHome -or !(Test-Path -LiteralPath "$JavaHome/bin/javac.exe" -PathType Leaf) -or
    !(Select-String -LiteralPath "$JavaHome/release" -Pattern '^JAVA_VERSION="25[.+\-"]' -Quiet)) {
    throw '请安装 JDK 25 并设置 JAVA_HOME，或在命令后加 -JavaHome "JDK 25 安装目录"。'
}
if ($PSScriptRoot -notmatch '^[Dd]:\\[A-Za-z0-9_\\.-]+$') { throw '请将压缩包完整解压到 D 盘短英文路径，如 D:\wv。' }
$tracked = 'JAVA_HOME','MAVEN_USER_HOME','TMP','TEMP','TMPDIR','ZHIJIE_MAIL_ENABLED','ZHIJIE_VOICE_ENABLED','ZHIJIE_RELAY_REVOCATION_ENABLED'
$before = @{}
foreach ($name in $tracked) { $before[$name] = [Environment]::GetEnvironmentVariable($name, 'Process') }
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
if (!$SelfTest -and [Security.Principal.WindowsPrincipal]::new($identity).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw '请用普通用户窗口运行，勿使用管理员权限。'
}
if (Get-NetTCPConnection -State Listen -LocalPort 18848 -ErrorAction SilentlyContinue) {
    throw '18848 已被占用，未启动。请确认上一轮是否结束。'
}
if ((Test-Path -LiteralPath "$PSScriptRoot\target") -and
    ((Get-Item -LiteralPath "$PSScriptRoot\target" -Force).Attributes -band [IO.FileAttributes]::ReparsePoint)) {
    throw '缓存目录不得重定向。'
}
$server = $null
$session = $null
Push-Location -LiteralPath $PSScriptRoot
try {
    $env:JAVA_HOME = (Resolve-Path -LiteralPath $JavaHome).Path
    $env:MAVEN_USER_HOME = Join-Path $PSScriptRoot 'target\maven'
    $env:TMP = $env:TEMP = $env:TMPDIR = (New-Item -ItemType Directory -Force 'target\temp').FullName
    $env:ZHIJIE_MAIL_ENABLED = $env:ZHIJIE_VOICE_ENABLED = $env:ZHIJIE_RELAY_REVOCATION_ENABLED = 'false'
    $cp = 'control-plane\target\local-preview-classpath.txt'
    if (!(Test-Path -LiteralPath $cp)) {
        Write-Host '首次运行，正在通过 Maven 下载依赖并编译后端。'
        $name = 'trial-' + [guid]::NewGuid().ToString('N') + '.txt'
        & .\mvnw.cmd --batch-mode --no-transfer-progress "-Dmaven.repo.local=$PSScriptRoot\target\m2" -pl control-plane test-compile dependency:build-classpath '-Dmdep.includeScope=test' "-Dmdep.outputFile=target/$name"
        if ($LASTEXITCODE -ne 0) { throw 'Maven 构建失败，未启动试用服务。' }
        $prepared = "control-plane\target\$name"
        $entries = (Get-Content -LiteralPath $prepared -Raw).Trim() -split ';'
        foreach ($entry in $entries) {
            if (!$entry -or !(Test-Path -LiteralPath $entry -PathType Leaf)) { throw '依赖不完整，未启动试用服务。' }
        }
        Move-Item -LiteralPath $prepared -Destination $cp
    }
    $classes = (New-Item -Type Directory -Force 'target\host').FullName
    $dependencies = "$PSScriptRoot\control-plane\target\classes;" + (Get-Content -LiteralPath $cp -Raw).Trim()
    if ($dependencies.Length -gt 29000) { throw '依赖路径过长，请重新解压到 D 盘全新英文短目录。' }
    & "$env:JAVA_HOME\bin\javac.exe" "-J-Djava.io.tmpdir=$env:TEMP" -encoding UTF-8 -cp $dependencies -d $classes "$PSScriptRoot\ChatTrial.java"
    if ($LASTEXITCODE -ne 0) { throw '试聊入口编译失败。' }
    $shim = "$classes\clean-cmd.exe"
    & "$env:SystemRoot\Microsoft.NET\Framework64\v4.0.30319\csc.exe" /nologo "/out:$shim" "$PSScriptRoot\scripts\local-preview\CleanCmd.cs"
    if ($LASTEXITCODE -ne 0) { throw 'Windows 命令行兼容入口编译失败。' }

    $session = Join-Path $PSScriptRoot ('target\s-' + [guid]::NewGuid().ToString('N').Substring(0,12))
    $null = New-Item -ItemType Directory -Path $session
    $acl = Get-Acl -LiteralPath $session
    $acl.SetAccessRuleProtection($true,$false)
    $acl.SetAccessRule([Security.AccessControl.FileSystemAccessRule]::new(
        $identity.User,'FullControl','ContainerInherit,ObjectInherit','None','Allow'))
    Set-Acl -LiteralPath $session -AclObject $acl
    $oldShell = $env:ComSpec
    try {
        $env:ComSpec = $shim
        $env:TEMP = $env:TMP = $env:TMPDIR = $session
        $javaArgs = @("-Djava.io.tmpdir=$session",'-XX:-UsePerfData','-cp',"$classes;$dependencies",'ChatTrial',$session,$PID)
        $server = Start-Process -FilePath "$env:JAVA_HOME\bin\java.exe" -ArgumentList $javaArgs -WorkingDirectory $PSScriptRoot -WindowStyle Hidden -PassThru -RedirectStandardOutput "$session\server.log" -RedirectStandardError "$session\error.log"
    } finally {
        $env:ComSpec = $oldShell
    }
    for ($i=0; $i -lt 120; $i++) {
        if ($server.HasExited) {
            if ($SelfTest) {
                foreach ($file in 'server.log','error.log') {
                    Get-Content -LiteralPath "$session/$file" | Select-String 'Exception|ERROR|FATAL|Caused by' |
                        Where-Object { $_.Line -notmatch '(?i)password|token|secret|credential|jdbc:' } | Select-Object -Last 10
                }
            }
            throw "启动失败，日志位于 $session。分享前请脱敏。"
        }
        if (Test-Path -LiteralPath "$session\ready.txt" -PathType Leaf) { break }
        Start-Sleep -Seconds 1
    }
    if (!(Test-Path -LiteralPath "$session\ready.txt")) { throw '等待后端启动超时。' }
    if ($SelfTest) {
        & python -B "$PSScriptRoot/chat-check.py" --origin http://127.0.0.1:18848 --credentials "$session/private.json"
        if ($LASTEXITCODE -ne 0) { throw '试聊验证失败。' }
        return
    }
    Write-Host "本轮四个独立账号保存在 $session\private.json。用记事本打开，只将对应的一条账号和密码私发给本人。"
    Write-Host '请勿分享 private.json 或整个目录。临时服务两小时后自动结束，账号和聊天记录将失效。'
    if ($LocalOnly) {
        Write-Host '仅本机检查，不开隧道。按 Q 结束。'
        while (!$server.HasExited) {
            if ([Console]::KeyAvailable -and [Console]::ReadKey($true).Key -eq [ConsoleKey]::Q) { break }
            Start-Sleep -Milliseconds 300
        }
    } else {
        & "$PSScriptRoot\Share-Chat.ps1" -SessionDirectory $session -ServerPid $server.Id -TemplatePath "$PSScriptRoot\Join-Chat.cmd.template"
    }
} finally {
    try {
        if ($server) {
            if (!$server.HasExited) {
                [IO.File]::WriteAllText("$session\stop",'')
                if (!$server.WaitForExit(45000)) { throw "没有确认正常停库，请保留 $session 并查看日志。" }
            }
            if ($server.ExitCode -ne 0 -or (Test-Path -LiteralPath "$session\database\PG_VERSION") -or
                (Test-Path -LiteralPath "$session\private.json")) {
                throw "未能确认本轮数据清理完成，请检查 $session，勿分享或覆盖。"
            }
            Write-Host '已确认后端停止，本轮临时数据库和账号文件已移除。'
        }
    } finally {
        foreach ($name in $tracked) { [Environment]::SetEnvironmentVariable($name, $before[$name], 'Process') }
        Pop-Location
    }
}
