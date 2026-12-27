"""Start or reuse a workbench server with the model profile API on Windows."""
from __future__ import annotations

import argparse
import json
import socket
import subprocess
import sys
import time
import webbrowser
from pathlib import Path
from urllib.request import ProxyHandler, build_opener

ROOT = Path(__file__).resolve().parents[1]
HTTP = build_opener(ProxyHandler({}))


def compatible(port: int) -> bool:
    try:
        with HTTP.open(f"http://127.0.0.1:{port}/api/health", timeout=1) as response:
            data = json.loads(response.read(65536))
            return (isinstance(data, dict) and data.get("service") == "tracecode"
                    and data.get("status") == "ok" and data.get("model_profiles") is True
                    and data.get("dynamic_escalation") is True)
    except (OSError, ValueError):
        return False


def choose_port(requested: int | None = None) -> tuple[int, bool]:
    ports = (requested,) if requested is not None else (8799, 18799, 18800)
    for port in ports:
        if not 1 <= port <= 65535:
            raise ValueError("端口应在 1 到 65535 之间。")
        with socket.socket() as sock:
            sock.settimeout(0.5)
            if sock.connect_ex(("127.0.0.1", port)) != 0:
                return port, False
        if compatible(port):
            return port, True
    raise RuntimeError("端口已被其他服务占用。请用 start_console.bat 加端口号指定新端口。")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("port", type=int, nargs="?")
    port, reuse = choose_port(parser.parse_args().port)
    url = f"http://127.0.0.1:{port}/"
    print("TraceCode · " + url, flush=True)
    if not reuse:
        proc = subprocess.Popen([sys.executable, str(ROOT / "scripts/start_server.py"),
                                 "--host", "127.0.0.1", "--port", str(port)],
                                cwd=ROOT, creationflags=subprocess.CREATE_NEW_CONSOLE)
        for _ in range(75):
            if compatible(port):
                break
            if proc.poll() is not None:
                return 1
            time.sleep(0.25)
        else:
            print("服务尚未就绪，请查看本地服务日志。")
            return 1
    webbrowser.open(url)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
