from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import httpx

from sekiro_ai.config import ROOT, Settings, load_env_file


load_env_file()


def configured_path(name: str, fallback: str | Path) -> Path:
    value = os.getenv(name, "").strip()
    return Path(value).expanduser() if value else Path(fallback)


DOCKER_DESKTOP = configured_path(
    "DOCKER_DESKTOP_PATH",
    Path(os.getenv("ProgramFiles", r"C:\Program Files")) / "Docker" / "Docker" / "Docker Desktop.exe",
)
DOCKER = configured_path("DOCKER_CLI_PATH", shutil.which("docker") or r"D:\Apps\Docker\resources\bin\docker.exe")
COMPOSE = configured_path("DIFY_COMPOSE_FILE", r"D:\Projects\dify\docker\docker-compose.yaml")
OLLAMA = configured_path("OLLAMA_CLI_PATH", shutil.which("ollama") or r"D:\Apps\Ollama\ollama.exe")
PYTHON = Path(sys.executable)
API_SCRIPT = ROOT / "run_sekiro_api.py"
PID_FILE = ROOT / "data" / "sekiro_api.pid"
LOG_DIR = ROOT / "logs"
CREATE_NO_WINDOW = 0x08000000
POWERSHELL = Path(shutil.which("powershell") or r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe")


def launcher_log(message: str) -> None:
    LOG_DIR.mkdir(exist_ok=True)
    timestamp = time.strftime("%Y-%m-%d %H:%M:%S")
    with (LOG_DIR / "launcher.log").open("a", encoding="utf-8") as handle:
        handle.write(f"[{timestamp}] {message}\n")


def reachable(url: str, timeout: float = 3.0) -> bool:
    try:
        return httpx.get(url, timeout=timeout).status_code < 500
    except httpx.HTTPError:
        return False


def wait_for(url: str, seconds: int) -> bool:
    deadline = time.time() + seconds
    while time.time() < deadline:
        if reachable(url):
            return True
        time.sleep(2)
    return False


def wait_for_docker(seconds: int) -> bool:
    deadline = time.time() + seconds
    while time.time() < deadline:
        result = subprocess.run(
            [str(DOCKER), "info"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=CREATE_NO_WINDOW,
        )
        if result.returncode == 0:
            return True
        time.sleep(3)
    return False


def detached(command: list[str], name: str) -> subprocess.Popen[bytes]:
    LOG_DIR.mkdir(exist_ok=True)
    stdout = (LOG_DIR / f"{name}.out.log").open("ab")
    stderr = (LOG_DIR / f"{name}.err.log").open("ab")
    return subprocess.Popen(
        command,
        cwd=ROOT,
        stdout=stdout,
        stderr=stderr,
        creationflags=CREATE_NO_WINDOW,
    )


def ensure_dify() -> None:
    if reachable("http://localhost"):
        return
    if not COMPOSE.is_file():
        raise RuntimeError("Dify Compose file not found. Set DIFY_COMPOSE_FILE in .env")
    if DOCKER_DESKTOP.exists():
        detached([str(DOCKER_DESKTOP)], "docker-desktop")
    if not wait_for_docker(90):
        raise RuntimeError("Docker engine failed to start within 90 seconds")
    subprocess.run(
        [str(DOCKER), "compose", "-f", str(COMPOSE), "up", "-d"],
        cwd=COMPOSE.parent,
        check=True,
        creationflags=CREATE_NO_WINDOW,
    )
    if not wait_for("http://localhost", 90):
        raise RuntimeError("Dify failed to start within 90 seconds")


def ensure_ollama(settings: Settings) -> None:
    endpoint = f"{settings.ollama_base_url}/api/tags"
    if reachable(endpoint):
        return
    if not OLLAMA.exists():
        raise RuntimeError("Ollama executable not found. Set OLLAMA_CLI_PATH in .env")
    detached([str(OLLAMA), "serve"], "ollama")
    if not wait_for(endpoint, 30):
        raise RuntimeError("Ollama failed to start within 30 seconds")


def ensure_api(settings: Settings) -> None:
    endpoint = f"http://{settings.api_host}:{settings.api_port}/health"
    if reachable(endpoint):
        return
    process = detached([str(PYTHON), str(API_SCRIPT)], "sekiro-api")
    PID_FILE.parent.mkdir(exist_ok=True)
    PID_FILE.write_text(str(process.pid), encoding="ascii")
    if not wait_for(endpoint, 30):
        raise RuntimeError("Sekiro API failed to start within 30 seconds")


def open_ui(url: str) -> None:
    escaped_url = url.replace("'", "''")
    command = f"Start-Process -FilePath '{escaped_url}'"
    subprocess.Popen(
        [str(POWERSHELL), "-NoProfile", "-WindowStyle", "Hidden", "-Command", command],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=CREATE_NO_WINDOW,
    )
    launcher_log(f"browser requested: {url}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Start Dify, Ollama and the Sekiro API service")
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    launcher_log("launcher invoked")
    settings = Settings.from_env()
    try:
        ensure_dify()
        ensure_ollama(settings)
        ensure_api(settings)
    except Exception as exc:
        launcher_log(f"startup failed: {exc}")
        raise
    base = f"http://{settings.api_host}:{settings.api_port}"
    health = httpx.get(f"{base}/health", timeout=5).json()
    launcher_log(
        f"services ready: status={health.get('status')} "
        f"dify={health.get('dify')} ollama={health.get('ollama')}"
    )
    print(json.dumps({"dify": settings.dify_base_url, "api": base, "docs": f"{base}/docs", "health": health}, ensure_ascii=False, indent=2))
    if not args.no_browser:
        open_ui(f"{base}/docs")


if __name__ == "__main__":
    main()
