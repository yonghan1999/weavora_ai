"""使用项目基线 JDK 独立编译并执行控制面的路由测试；不启动生产服务。"""
import os
from pathlib import Path
import subprocess
import tempfile

WS = Path(__file__).resolve().parents[1]
PKG = Path("app/weavora/zhijie/controlplane/voice")
SRC = WS / "control-plane/src"
ROOT = WS.parents[2] / "var/tmp/zhijie-peer-voice"


def main():
    ROOT.mkdir(parents=True, exist_ok=True)
    java_home = os.environ.get("JAVA_HOME")
    def tool(name):
        return str(Path(java_home) / "bin" / name) if java_home else name
    with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
        if Path(tmp).resolve().parent != ROOT.resolve():
            raise RuntimeError("临时目录越界")
        env = dict(os.environ, TEMP=tmp, TMP=tmp, TMPDIR=tmp)
        opts = ["-XX:-UsePerfData", f"-Djava.io.tmpdir={tmp}"]
        subprocess.run([tool("javac"), *("-J" + o for o in opts), "--release", "25", "-proc:none",
                        "-encoding", "UTF-8", "-d", tmp, SRC/"main/java"/PKG/"RoomRouter.java",
                        SRC/"test/java"/PKG/"RoomRouterCheck.java"], env=env, check=True)
        subprocess.run([tool("java"), *opts, "-cp", tmp, ".".join((*PKG.parts, "RoomRouterCheck"))], env=env, check=True)


if __name__ == "__main__":
    main()
