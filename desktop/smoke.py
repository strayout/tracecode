"""Windows desktop integration check. Run after building both pages, sidecar and Tauri."""
from __future__ import annotations

import ctypes
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
from ctypes import wintypes
from pathlib import Path
from urllib.request import ProxyHandler, build_opener

ROOT = Path(__file__).resolve().parents[1]
EXE = Path(os.environ.get("CARGO_TARGET_DIR", ROOT / "desktop/src-tauri/target")).resolve() / "release/tracecode-desktop.exe"
PORT = int(os.environ.get("TRACECODE_SMOKE_PORT", "18799"))
BASE = f"http://127.0.0.1:{PORT}"
HTTP = build_opener(ProxyHandler({}))


def fetch(path: str) -> bytes:
    with HTTP.open(BASE + path, timeout=3) as response:
        return response.read()


def listening() -> bool:
    with socket.socket() as sock:
        sock.settimeout(0.5)
        return sock.connect_ex(("127.0.0.1", PORT)) == 0


def close_window(pid: int) -> None:
    # Tauri windows may start hidden. Ask only our workbench to exit normally.
    user = ctypes.WinDLL("user32", use_last_error=True)
    callback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]

    @callback
    def visit(hwnd, _):
        owner = wintypes.DWORD()
        user.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid:
            title = ctypes.create_unicode_buffer(256)
            user.GetWindowTextW(hwnd, title, len(title))
            if title.value.startswith("TraceCode"):
                user.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE
        return True

    user.EnumWindows(visit, 0)


def main() -> None:
    if PORT not in (18799, 18800):
        raise SystemExit("Smoke test requires an isolated desktop port.")
    if sys.platform != "win32" or not EXE.is_file():
        raise SystemExit("Build the Windows release first.")
    if listening():
        raise SystemExit(f"Port {PORT} is busy. Leaving the existing service untouched.")
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("OPENAI_", "TRACECODE_"))}
    with tempfile.TemporaryDirectory(prefix="tracecode-desktop-") as home:
        env.update(TRACECODE_HOME=home, TRACECODE_DESKTOP_PORT=str(PORT), LOCALAPPDATA=home,
                   TRACECODE_STORAGE_BACKEND="sqlite", TRACECODE_EVENT_BUS="memory",
                   PYTHON_DOTENV_DISABLED="1", WEBVIEW2_USER_DATA_FOLDER=str(Path(home) / "webview"))
        startup = subprocess.STARTUPINFO()
        startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startup.wShowWindow = subprocess.SW_HIDE
        start = time.monotonic()
        app = subprocess.Popen([str(EXE)], cwd=home, env=env, startupinfo=startup)
        try:
            while True:
                if app.poll() is not None or time.monotonic() - start > 60:
                    raise RuntimeError(f"Desktop failed to start (exit={app.returncode})")
                try:
                    health = json.loads(fetch("/api/health"))
                    break
                except OSError:
                    time.sleep(0.3)
            for key, value in dict(service="tracecode", status="ok", model_profiles=True, dynamic_escalation=True, storage_backend="sqlite", event_bus="memory").items():
                if health.get(key) != value:
                    raise RuntimeError(f"Unexpected {key} in health response")
            if health["mcp_status"]["connected_count"] < 1:
                raise RuntimeError("Bundled MCP server did not connect")
            if "/api/runs/{run_id}/verify" not in json.loads(fetch("/openapi.json"))["paths"]:
                raise RuntimeError("Missing patch verification endpoint")
            from urllib.request import Request
            request = Request(BASE + "/api/model-profiles", headers={"X-TraceCode-Client": "workbench"})
            with HTTP.open(request, timeout=4) as response:
                catalog = json.load(response)
                if catalog["profiles"][0]["id"] != "default" or "api_key" in catalog["profiles"][0]:
                    raise RuntimeError("Invalid model catalog")
            headers = {"Origin": "http://tauri.localhost", "X-TraceCode-Client": "workbench",
                       "Content-Type": "application/json"}
            sample = dict(base_url="https://example.invalid/v1", api_key="offline-smoke-only", models=["demo"])
            save = Request(request.full_url, data=json.dumps(sample).encode(), headers=headers)
            with HTTP.open(save, timeout=4) as response:
                profile = json.load(response)[0]
                if response.headers.get("Access-Control-Allow-Origin") != headers["Origin"]:
                    raise RuntimeError("Model setup not accessible from Tauri")
            with HTTP.open(request, timeout=4) as response:
                catalog = json.load(response)
                if (catalog["storage"] != "windows" or catalog["profiles"][-1] != profile
                        or sample["api_key"] in str(catalog)):
                    raise RuntimeError("Windows model profile storage failed")
            remove = Request(request.full_url + "/" + profile["id"], headers=headers, method="DELETE")
            with HTTP.open(remove, timeout=4) as response:
                if not json.load(response)["deleted"]:
                    raise RuntimeError("Unable to delete test profile")
            print("Tauri origin and Windows encrypted model profile round-trip passed")
            for path, folder in [("/", "workbench-web"), ("/console", "web")]:
                content = fetch(path)
                if content != (ROOT / folder / "dist/index.html").read_bytes():
                    raise RuntimeError(f"Stale or missing {folder} in sidecar")
                print(f"{path} {len(content)} bytes")
            print(f"SQLite, memory bus, MCP, both pages and verification endpoint ready in {time.monotonic()-start:.1f}s")
        finally:
            if app.poll() is None:
                close_window(app.pid)
                try:
                    app.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    if app.poll() is None:
                        subprocess.run(["taskkill", "/F", "/T", "/PID", str(app.pid)], check=False)
                    raise
        if app.returncode or listening():
            raise RuntimeError(f"Desktop shutdown failed (exit={app.returncode}, port busy={listening()})")
        print(f"Desktop exited and released port {PORT}")


if __name__ == "__main__":
    main()
