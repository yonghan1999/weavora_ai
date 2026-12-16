"""隔离 Chrome 与两个本机 WebRTC 端点；不使用麦克风、生产信令或外部 ICE。"""
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import tempfile
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

HERE = Path(__file__).resolve().parent


def main():
    chrome = os.environ.get("CHROME_PATH") or shutil.which("google-chrome") or shutil.which("chromium")
    if not chrome and os.name == "nt":
        chrome = Path(os.environ['ProgramFiles']) / 'Google/Chrome/Application/chrome.exe'
    if not chrome or not Path(chrome).is_file():
        raise RuntimeError('请用 CHROME_PATH 指定现有 Chromium 浏览器')
    route = '/' + secrets.token_hex(24)
    html = (HERE / 'probe.html').read_bytes()
    report = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            if self.path != route:
                return self.send_error(404)
            self.send_response(200)
            self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.send_header('Content-Length', str(len(html)))
            self.end_headers()
            self.wfile.write(html)

        def do_POST(self):
            size = int(self.headers.get('Content-Length', '0'))
            if self.path != route or not 0 < size <= 4096:
                return self.send_error(400)
            report.append(json.loads(self.rfile.read(size)))
            self.send_response(204)
            self.end_headers()

    # 临时目录固定在工作流忽略的 var/tmp 下，仅清理本轮生成的目录。
    root = HERE.parents[4] / 'var/tmp/zhijie-peer-voice'
    root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=root) as folder, HTTPServer(('127.0.0.1', 0), Handler) as server:
        if Path(folder).resolve().parent != root.resolve():
            raise RuntimeError('临时目录越界')
        server.timeout = .5
        env = {**os.environ, 'TEMP': folder, 'TMP': folder, 'TMPDIR': folder}
        url = f'http://127.0.0.1:{server.server_port}{route}'
        flags = ['--headless', '--disable-background-networking', '--disable-extensions', '--disable-sync', '--no-first-run', '--no-default-browser-check', '--autoplay-policy=no-user-gesture-required', '--mute-audio', f'--user-data-dir={folder}/profile', url]
        with subprocess.Popen([str(chrome), *flags], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as proc:
            try:
                deadline = time.monotonic() + 50
                while not report and proc.poll() is None and time.monotonic() < deadline:
                    server.handle_request()
            finally:
                if proc.poll() is None:
                    if os.name == 'nt':
                        subprocess.run(['taskkill', '/PID', str(proc.pid), '/T', '/F'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
                    else:
                        proc.terminate()
                proc.wait(timeout=10)
    if not report or 'error' in report[0]:
        raise RuntimeError(report or '未收到音频测试结果')
    ends = report[0]['ends']
    if len(ends) != 2 or any(row['sentHz'] != src or row['expectedHz'] != dst or abs(row['decodedHz']-dst) >= 25 or row['packets'] <= 0 or row['path'] != 'host-host' or row['codec'].lower() != 'audio/opus' for row, src, dst in zip(ends, (440,880), (880,440))):
        raise RuntimeError('媒体观测与预期不符')
    print(json.dumps({'scope':'single-host synthetic audio, two peer connections', 'ends': ends}, ensure_ascii=True))


if __name__ == '__main__':
    main()
