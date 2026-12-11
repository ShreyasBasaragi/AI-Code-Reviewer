"""Build and serve the CodeMentor console on a single origin."""

import argparse
import os
import subprocess
import sys
from pathlib import Path

import uvicorn
from dotenv import load_dotenv


def check_host(host, allow_remote):
    if host not in ("127.0.0.1", "localhost") and not allow_remote:
        raise SystemExit(
            "Remote binding refused. Use --allow-remote for a trusted proxy."
        )
    if allow_remote:
        print(
            "WARNING: There is no authentication. Anyone who can reach the server can use the saved GitHub token."
        )


def main():
    parser = argparse.ArgumentParser(prog="codementor")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=5173)
    parser.add_argument("--allow-remote", action="store_true")
    args = parser.parse_args()
    check_host(args.host, args.allow_remote)
    root = Path(__file__).resolve().parent
    os.chdir(root)
    vite = root / "frontend/node_modules/vite/bin/vite.js"
    if not vite.is_file():
        sys.exit("Install frontend packages first with npm --prefix frontend ci")
    subprocess.run(["node", str(vite), "build"], cwd=root / "frontend", check=True)
    load_dotenv(root / ".env", encoding="utf-8-sig")
    uvicorn.run(
        "app.console.api:create_app",
        factory=True,
        host=args.host,
        port=args.port,
        proxy_headers=False,
        access_log=False,
    )


if __name__ == "__main__":
    main()
