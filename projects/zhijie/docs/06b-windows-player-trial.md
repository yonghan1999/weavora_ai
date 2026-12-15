# Windows 两组玩家试用

当前只推进一件事。让两组首次玩家使用同一个安装包，自行完成安装、邮箱验证、点击邀请、双向听辨和至少十分钟同局游戏。先由组织者预演，预演成功才约玩家。

- **当前状态**　主项目 `zhijie` 处于 G 独立测试。尚缺非生产服务、Windows 构建机、最终安装包和现场记录。旧报告对应改动前的版本，需要重新取证。不要提交发布评审。
- **版本范围**　以 `develop` 的 `projects/zhijie/workspace` 为准。继续用 LiveKit 和现有联机中继。`zhijie-peer-voice` 暂停，不合入本次候选。不要分发历史 ZIP、本机回环包、currentUser 预览包或内网补丁。
- **交给玩家**　仅提供同一安装包、可收信的测试邮箱及本轮房间邀请。以下命令、服务器配置、故障脚本和记录单仅供组织者。测试包未签名。先确认受控试用范围、组织方信任与分发许可，系统拒绝时停止并保留现象，不指导玩家关闭防护。

## 1. 准备一套独立测试服务

可先将控制面、语音和中继放在同一台隔离测试机，使用独立测试库、域名及账号。所有路径相对 `projects/zhijie/workspace`。密钥由服务管理工具注入对应进程，不写进 Git、客户端、群消息或现场记录。

| 服务 | 组织者准备 | 预演必须看到 |
| --- | --- | --- |
| 控制面 | 使用 JDK 25 和独立 PostgreSQL。运行 `sh mvnw -pl control-plane -am package`（Windows 用 `.\mvnw.cmd`）。按[数据库迁移说明](../workspace/ops/database/migrate.md)分开迁移和运行账号。用[应用变量](../workspace/control-plane/src/main/resources/application.yml) 中的 `ZHIJIE_DATABASE_*` 注入运行凭据，设置 `SPRING_PROFILES_ACTIVE=runtime`，启动本次构建的 JAR。 | 普通账号能注册、登录，两个客户端的消息能同步。 |
| HTTPS 和 WSS | 用[控制面反向代理示例](../workspace/ops/control-plane.nginx.conf.example) 配置可信证书，按[同步入口说明](../workspace/ops/control-plane-sync.md)核对 API、WebSocket 升级和两项邀请资源。 | 从玩家网络访问邀请页，现有窗口能收到邀请。公网健康、管理端点保持不可访问。 |
| 邮件 | 参考[邮件变量](../workspace/ops/mail.env.example)，在控制面启用 `ZHIJIE_MAIL_ENABLED`，配置真实测试发件人、SMTP 认证和 TLS。 | 普通测试邮箱收到本轮验证码并完成验证。 |
| 语音 | 启用 `ZHIJIE_VOICE_ENABLED`，配置 LiveKit 的 API key、secret、独立信令鉴权密钥、内网管理 URL 与单独的公网 `wss://` 域名。按 [render-voice-signaling.py](../workspace/ops/render-voice-signaling.py) 用 `--output-directory` 写入仓库外全新私有目录。检查 nginx 的 auth_request 模块及配置。按 LiveKit 部署开放必要媒体通路。 | 跨网实测两边都听得见，静音后对方听不到，恢复后可复述新短句。只看到已连接不算通过。 |
| 联机 | 从本次源码构建 `cargo build --release --locked -p zhijie-relay`。给 Relay 配置可达的 UDP 监听、受信证书和控制面校验地址，详见下表。 | 两机获得不同虚拟地址。分别确认直连及需要中继时的数据通路，实际加入同局。TCP 端口检查不能证明 QUIC 可用。 |

### Relay 与控制面配对

| 进程 | 配置 |
| --- | --- |
| Relay | `ZHIJIE_RELAY_LISTEN` 绑定可接收测试流量的 IPv4 和 UDP 端口。玩家构建参数使用映射后两组网络都能到达的 IPv4 和端口。不能填回环或通配地址。 |
| Relay | `ZHIJIE_RELAY_CERT_DER` 为与证书域名匹配的叶证书，`ZHIJIE_RELAY_KEY_DER` 为 PKCS#8 DER 私钥。可用 `ZHIJIE_RELAY_INTERMEDIATES_DER` 依次列出直接签发者及上级中间证书的 DER 文件路径，Linux 用冒号分隔，Windows 用分号分隔。不发送根证书。客户端使用 WebPKI 根，不能靠给玩家安装私有 CA 解决。 |
| 两者 | `ZHIJIE_RELAY_MANAGEMENT_KEY` 一致，用于校验票据。Relay 的 `ZHIJIE_CONTROL_PLANE_URL` 指向私有控制面，同机默认 `http://127.0.0.1:8080`。公网入口不转发内部验证接口。 |
| 两者 | 用另一把独立随机密钥设置 `ZHIJIE_RELAY_REVOCATION_KEY`，控制面启用 `ZHIJIE_RELAY_REVOCATION_ENABLED`。同机管理地址用默认回环端口 40001，验证退房后旧资格失效。不对公网开放管理端口。 |

## 2. 准备 Windows 构建机

使用 Windows x64，解压或检出到 D 盘短路径。以下 PowerShell 在 **workspace** 目录运行。准备 Python 3.12+、Node.js 22+ / npm、Rust 1.95 MSVC、MSVC C++ 构建工具、Windows SDK 和 7-Zip。使用普通用户，构建与本机预览不要并行。

```powershell
$env:TEMP = "$PWD\target\trial-temp"
New-Item -ItemType Directory -Path $env:TEMP -Force | Out-Null
$env:TMP = $env:TMPDIR = $env:TEMP
$env:CARGO_HOME = "$PWD\target\local-native\cargo"
$env:npm_config_cache = "$PWD\target\npm-cache"
$env:RUSTUP_AUTO_INSTALL = '0'
npm install --prefix target/packaging-tools --no-audit --no-fund --ignore-scripts "@tauri-apps/cli@2.12.5"
if ($LASTEXITCODE) { throw "Tauri CLI 安装失败" }
cargo fetch --locked
if ($LASTEXITCODE) { throw "Cargo 依赖准备失败" }
python -B packaging/windows/player_trial.py doctor
```

`doctor` 只查平台、命令和缓存目录。首次构建仍需准备与锁定版本匹配的 Windows x64 release WebRTC SDK 和 Tauri NSIS 工具，见[从源码重新构建](../workspace/packaging/windows/candidate-build.md#从源码重新构建)。不要跳过校验、修改摘要或覆盖已有产物。若版本不符，先查 Git 属性和来源。可先运行以下检查，每步失败即停止。

```powershell
python -B packaging/windows/test-player-trial.py -v
python -B packaging/windows/test-prepare-wintun.py -v
python -B packaging/windows/test-verify-package.py -v
node scripts/test-release.mjs --contract
```

## 3. 预检并生成唯一候选

只输入三项公开信息。控制面使用小写 HTTPS 源，不带路径、末尾斜杠、凭据或默认端口。Relay 使用 IPv4:UDP端口和证书域名。域名必须与真实证书匹配。构建机和玩家电脑都不应设置旧的 `ZHIJIE_CONTROL_PLANE_URL` 或 `ZHIJIE_HELPER_SOCKET` 覆盖值。

```powershell
$origin = Read-Host '控制面 HTTPS 源'
$relay = Read-Host 'Relay IPv4:UDP端口'
$name = Read-Host 'Relay 证书域名'
$trial = @('--origin', $origin, '--relay', $relay, '--relay-name', $name)
python -B packaging/windows/player_trial.py check @trial
if ($LASTEXITCODE) { throw "邀请入口或配置尚未就绪" }
python -B packaging/windows/player_trial.py build @trial
if ($LASTEXITCODE) { throw "候选包未生成，禁止发包" }
```

- `check` 可在其他网络独立使用，只读比对 HTTPS 邀请页面和脚本的类型、内容，拒绝重定向。它不登录、不发邮件、不测试语音或 UDP。
- `build` 会重复预检，把三项公开配置传给构建子进程，调用原有机器级 NSIS 构建和八个文件的核验，再检查桌面与 Helper 是否含预期配置。若原始输出目录 `target/release/bundle/nsis` 已有同名 EXE，先由组织者移到独立归档。不要用旧 EXE 冒充新结果。
- 成功后使用 `target/player-trials/<安装包 SHA-256>/`。只有 `player/` 里的 EXE 面向玩家。组织者保留 `organizer.json`、两份空白记录单、源码版本和构建日志。用 `Get-FileHash -Algorithm SHA256` 核对安装包与记录单。配置变更须重建，版本号相同也要比较摘要。
- 发生故障，立即停发，保留旧包、两端脱敏记录和首个失败步骤。回退时先退出桌面并等待 Helper 清理，用此前验证过的配套版本恢复，不能混搭驱动或连接生产库。没有可用旧版时停测。

## 4. 组织者预演成功后，再交给两组玩家

1. 先用两台独立 Windows 电脑和测试账号跑通完整旅程。核对 WebView2、普通权限启动、系统协议注册、邀请冷启动及已有窗口接管、拒绝提权后重试。任何一步需要命令行补救，先回到修复。
2. A、B 两组各安排两位首次玩家。用同一 SHA-256，至少一轮干净安装，另做一次从上一候选升级。按 [06a 现场单](06a-windows-first-use-field-test.md) 分别记录，外部邀请、故障恢复与正常旅程分开。不要提示操作。目标为五分钟内首次互听，双方复述现场随机短句，静音和恢复正确，实玩至少十分钟。只记耗时、结果、脱敏证据编号，不保存真实链接、验证码或录音。
3. 任一组依赖研发介入或需手动修包即失败。没有上一候选就把升级记为未验证。修复或换包后，两组都按最终版重测。参见[体验目标](04b-user-experience-goals.md)。
4. 在完整仓库由独立测试角色对当前代码重跑 `checks.json` 中 G 的五项检查，三条用例关联各自证据，核对 [07 报告](07-test-report.md) 与现场结果。运行 `python zhijie.py validate zhijie`。手工试用不能替代工作流检查，自动检查也不能替代玩家记录。重试用尽时由人处理，不清空历史或代审批。此流程不发布、不部署生产。

| 独立检查 | 关联用例或准备事项 |
| --- | --- |
| `independent-full-regression` | `TC-LOCAL-REGRESSION`，需要完整 Java、Rust 和桌面构建环境 |
| `room-invitation` | `TC-ROOM-INVITATION`，覆盖三种身份进入指定房间 |
| `external-room-link` | `TC-EXTERNAL-ROOM-LINK`，从外部分享页接入 |
| `independent-first-use-browser` | 桌面 UI 浏览器回归，使用已安装的 Chrome 或 Edge |
| `invitation-https-edge` | 先准备 nginx。当前登记命令引用旧机器的 `target/voice-validation-434ecd1/tools/nginx.exe`，执行前确认可用。路径有变时通过工作流 CLI 重新登记，不能手改证据。 |

## GitHub Actions 构建

向 `develop` 普通推送且最后一条提交信息含 `[windows-build]` 时，Windows installer 会构建该次推送的提交。在 GitHub Actions 对应运行的 Artifacts 下载 `Weavora-local-unsigned-<提交号>`，解压后对照摘要检查 `LOCAL-ONLY-x64-setup.exe`。该包默认连接本机回环，只测安装和启动，不发给异地玩家。构建不会部署测试服或发布 Release，制品保留 7 天。

手动构建需先让默认分支包含该工作流。选择 `player` 时从 develop 构建，预先在仓库 Actions 变量中设置 `TRIAL_ORIGIN`、`TRIAL_RELAY`、`TRIAL_RELAY_NAME`。仅用可公开的测试地址，GitHub 托管运行器必须能访问邀请页。仓库公开时，运行日志和制品亦可能被其他人查看。需要限定试用人员的版本请在受控环境构建和分发。
