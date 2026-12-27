"""Build TraceCode FastAPI backend as a standalone PyInstaller sidecar for Tauri 2."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BINARIES_DIR = ROOT / "desktop" / "src-tauri" / "binaries"
SIDECAR_NAME = "tracecode-server-x86_64-pc-windows-msvc"


def main() -> int:
    BINARIES_DIR.mkdir(parents=True, exist_ok=True)
    entry = ROOT / "scripts" / "start_server.py"
    dist_dir = ROOT / "desktop" / "pyi_dist"
    build_dir = ROOT / "desktop" / "pyi_build"
    mcp_cfg = ROOT / "tracecode_mcp.json"
    ui_args: list[str] = []
    for folder in ("web", "workbench-web"):
        page = ROOT / folder / "dist" / "index.html"
        if not page.is_file():
            raise SystemExit(f"Build the UI first: npm --prefix {folder} run build")
        ui_args.extend(["--add-data", f"{page}{os.pathsep}{folder}/dist"])

    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onefile",
        # Unused optional SDK dependencies from the development environment.
        # User code and pytest run in the Docker image, outside this sidecar.
        "--exclude-module", "numpy",
        "--exclude-module", "PIL",
        "--name",
        SIDECAR_NAME,
        "--distpath",
        str(dist_dir),
        "--workpath",
        str(build_dir),
        "--specpath",
        str(build_dir),
        "--paths",
        str(ROOT),
        "--add-data",
        f"{mcp_cfg}{os.pathsep}.",
        *ui_args,
        "--hidden-import",
        "uvicorn.logging",
        "--hidden-import",
        "uvicorn.loops",
        "--hidden-import",
        "uvicorn.loops.auto",
        "--hidden-import",
        "uvicorn.protocols",
        "--hidden-import",
        "uvicorn.protocols.http",
        "--hidden-import",
        "uvicorn.protocols.http.auto",
        "--hidden-import",
        "uvicorn.protocols.websockets",
        "--hidden-import",
        "uvicorn.protocols.websockets.auto",
        "--hidden-import",
        "uvicorn.lifespan",
        "--hidden-import",
        "uvicorn.lifespan.on",
        "--hidden-import",
        "pymysql",
        "--hidden-import",
        "sqlalchemy.dialects.mysql.pymysql",
        "--hidden-import",
        "redis",
        "--hidden-import",
        "tracecode.mcp.repo_intel_server",
        "--collect-submodules",
        "tracecode",
        str(entry),
    ]
    print("Running:", " ".join(cmd), flush=True)
    proc = subprocess.run(cmd, cwd=str(ROOT))
    if proc.returncode != 0:
        return proc.returncode

    built = dist_dir / f"{SIDECAR_NAME}.exe"
    target = BINARIES_DIR / f"{SIDECAR_NAME}.exe"
    shutil.copy2(built, target)
    print(f"SIDECAR_BUILT {target} ({target.stat().st_size:,} bytes)", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
