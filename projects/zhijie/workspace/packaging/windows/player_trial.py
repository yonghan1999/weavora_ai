"""两组 Windows 玩家试用。只读取公开的服务信息，不登录、不部署、不运行安装器。"""

import argparse
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tempfile
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, build_opener

ROOT = Path(__file__).resolve().parents[2]
WINDOWS = ROOT / "packaging/windows"
JOIN = ROOT / "control-plane/src/main/resources/static/join"
FORM = ROOT.parent / "docs/06a-windows-first-use-field-test.md"
BUNDLE = ROOT / "target/release/bundle/nsis"


def validate_dns(name):
    labels = name.split(".")
    if (len(name) > 253 or len(labels) < 2
            or not all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", part) for part in labels)
            or not re.search("[a-z]", labels[-1])
            or re.fullmatch("0x[0-9a-f]+", labels[-1])
            or labels[-1] in {"localhost", "test", "invalid", "example", "local"}
            or ".".join(labels[-2:]) in {"example.org", "example.net", "example.com"}):
        raise ValueError("请使用测试服务的真实小写 DNS 域名，不能使用示例、回环或主机别名")


def settings(origin, relay, name):
    match = re.fullmatch(r"https://([a-z0-9.-]+)(?::([1-9][0-9]{0,4}))?", origin)
    if not match or (match[2] and (int(match[2]) > 65535 or match[2] == "443")):
        raise ValueError("控制面须为规范 HTTPS 源，去除凭据、默认端口、路径、尾斜杠和查询参数")
    validate_dns(match[1])
    validate_dns(name)
    host, _, port = relay.partition(":")
    if not re.fullmatch(r"[1-9][0-9]{0,4}", port) or int(port) > 65535:
        raise ValueError("Relay 需要 IPv4:端口")
    try:
        ip = ipaddress.IPv4Address(host)
    except ValueError:
        raise ValueError("Relay 需要 IPv4:端口") from None
    if (not 1 <= ip.packed[0] < 224 or ip.is_loopback or ip.is_link_local
            or host.startswith(("192.0.2.", "198.51.100.", "203.0.113."))):
        raise ValueError("Relay 地址不可用于玩家试用")
    return {"ZHIJIE_PACKAGED_CONTROL_PLANE_ORIGIN": origin,
            "ZHIJIE_PACKAGED_RELAY_ADDRESS": relay,
            "ZHIJIE_PACKAGED_RELAY_SERVER_NAME": name}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def check_invites(origin):
    opener = build_opener(NoRedirect())
    for filename, types in (("index.html", {"text/html"}),
                            ("invite-page.js", {"text/javascript", "application/javascript"})):
        expected = (JOIN / filename).read_bytes()
        try:
            with opener.open(f"{origin}/join/{filename}", timeout=10) as response:
                if (response.status != 200 or response.headers.get_content_type() not in types
                        or response.read(len(expected) + 1) != expected):
                    raise ValueError(f"{filename} 状态、类型或内容与本次控制面不一致")
        except HTTPError as exc:
            exc.close()
            raise ValueError(f"{filename} 返回 HTTP {exc.code}，不接受重定向") from None


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def verify_payload(installer, env):
    release = ROOT / "target/release"
    result = subprocess.run([
        sys.executable, "-B", WINDOWS / "verify-package.py", installer,
        "--binaries", release, "--scripts", ROOT / "scripts/local-preview",
        "--driver", ROOT / "target/windows-bundle",
    ], cwd=ROOT, check=True, capture_output=True, encoding="utf-8",
        env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    report = json.loads(result.stdout)
    # 同次构建的八个文件由 verify-package 核对。再防止误用回环或旧环境的缓存程序。
    for binary, keys in (
        ("zhijie-shell.exe", ["ZHIJIE_PACKAGED_CONTROL_PLANE_ORIGIN"]),
        ("zhijie-helper.exe", ["ZHIJIE_PACKAGED_RELAY_ADDRESS", "ZHIJIE_PACKAGED_RELAY_SERVER_NAME"]),
    ):
        data = (release / binary).read_bytes()
        if (hashlib.sha256(data).hexdigest() != report["productFiles"][binary]
                or any(env[key].encode("ascii") not in data for key in keys)):
            raise ValueError(f"{binary} 与本次试用配置或包内文件不符，请检查构建缓存")
    return report


def stage(installer, env, report, output):
    """先在同一磁盘的隔离目录核对，失败不留半成品，不覆盖现场记录。"""
    sha = report["sha256"]
    destination = output / sha
    if destination.exists():
        raise FileExistsError("该安装包已归档，请保留原有记录")
    with tempfile.TemporaryDirectory(dir=output, prefix="staging-") as scratch:
        kit = Path(scratch) / "trial"
        player = kit / "player"
        player.mkdir(parents=True)
        copy = player / installer.name
        shutil.copyfile(installer, copy)
        if digest(copy) != sha:
            raise ValueError("归档副本与核验过的安装包摘要不一致")
        manifest = {**report, "publicEndpoints": env, "signed": False,
                    "scope": "installer payload and HTTPS invite assets only"}
        (kit / "organizer.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n",
                                            encoding="utf-8")
        form = FORM.read_text(encoding="utf-8")
        for group in ("A", "B"):
            header = f"组别 {group} · 预期安装包 {installer.name} · SHA-256 `{sha}`\n\n"
            (kit / f"group-{group}.md").write_text(header + form, encoding="utf-8")
        kit.rename(destination)
    return destination


def check_builder():
    missing = []
    if sys.platform != "win32" or platform.machine().lower() not in {"amd64", "x86_64"}:
        missing.append("Windows x64")
    if ROOT.drive.upper() != "D:":
        missing.append("D 盘工作区")
    if sys.version_info < (3, 12):
        missing.append("Python 3.12+")
    for command in ("python", "node", "npm", "rustc", "cargo", "powershell"):
        if not shutil.which(command):
            missing.append(command)
    if not shutil.which("7z") and not Path("C:/Program Files/7-Zip/7z.exe").is_file():
        missing.append("7-Zip")
    if not (ROOT / "target/packaging-tools/node_modules/@tauri-apps/cli/tauri.js").is_file():
        missing.append("工作区 Tauri CLI")
    if not (ROOT / "target/local-native/cargo/registry/cache").is_dir():
        missing.append("工作区 Cargo 缓存")
    if missing:
        raise ValueError("构建机尚缺 " + "、".join(missing))


def build(env):
    config = json.loads((ROOT / "desktop/shell/tauri.conf.json").read_text(encoding="utf-8"))
    installer = BUNDLE / f"{config['productName']}_{config['version']}_x64-setup.exe"
    target = ROOT / "target"
    output = target / "player-trials"
    if output.resolve() != output or installer.resolve() != installer:
        raise ValueError("试用包路径不能重定向")
    output.mkdir(parents=True, exist_ok=True)
    # 不让上一次构建的安装器冒充本次结果，也不删除原文件。
    if installer.exists():
        raise FileExistsError(f"请先将上次的安装器移入独立归档目录：{installer}")
    ps = (Path(shutil.which("pwsh") or "pwsh.exe") if os.environ.get("GITHUB_ACTIONS") == "true"
          else Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe")
    subprocess.run([ps, "-NoProfile", "-NonInteractive", "-File", WINDOWS / "build-candidate.ps1"],
                   cwd=ROOT, env={**os.environ, **env}, check=True)
    report = verify_payload(installer, env)
    return stage(installer, env, report, output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("doctor", help="离线检查 Windows 构建机")
    for action, help_text in (("check", "预检公开地址和邀请入口"), ("build", "预检并构建未签名候选包")):
        command = actions.add_parser(action, help=help_text)
        command.add_argument("--origin", required=True, help="控制面 HTTPS 源")
        command.add_argument("--relay", required=True, help="玩家可达的 Relay IPv4:UDP端口")
        command.add_argument("--relay-name", required=True, help="Relay 证书对应域名")
    args = parser.parse_args()
    try:
        if args.action in {"doctor", "build"}:
            check_builder()
        if args.action == "doctor":
            print("基础工具和缓存目录存在。SDK、工具版本与依赖完整性仍需实际构建验证。")
            return
        env = settings(args.origin, args.relay, args.relay_name)
        check_invites(args.origin)
        print("公开地址格式和 HTTPS 邀请资源通过。邮件、WSS、真实语音及 QUIC 联机仍需实测。")
        if args.action == "build":
            print("未签名候选包及空白记录单：", build(env))
            print("先由组织者在两台测试机做安装、通话和联机预演，不自动分发。")
    except subprocess.CalledProcessError as exc:
        parser.exit(1, f"构建或载荷核验失败，退出码 {exc.returncode}。请复核原构建输出和 7-Zip。\n")
    except (ValueError, OSError) as exc:
        parser.exit(1, f"试用准备中止：{exc}\n")


if __name__ == "__main__":
    main()
