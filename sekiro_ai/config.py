from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def load_env_file(path: Path | None = None) -> None:
    """Load a small .env file without adding a runtime dependency."""
    env_path = path or ROOT / ".env"
    if not env_path.exists():
        return
    for raw_line in env_path.read_text(encoding="utf-8-sig").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def _int_env(name: str, default: int) -> int:
    value = os.getenv(name, "").strip()
    return int(value) if value else default


@dataclass(frozen=True)
class Settings:
    root: Path = ROOT
    dify_base_url: str = "http://localhost"
    console_email: str = field(default="", repr=False)
    console_password: str = field(default="", repr=False)
    primary_app_id: str = ""
    dataset_id: str = ""
    primary_api_key: str = field(default="", repr=False)
    fallback_app_id: str = ""
    fallback_api_key: str = field(default="", repr=False)
    ollama_base_url: str = "http://localhost:11434"
    ollama_chat_model: str = "qwen3:4b"
    ollama_embedding_model: str = "qwen3-embedding:0.6b"
    api_host: str = "127.0.0.1"
    api_port: int = 8088
    api_user: str = "sekiro-local-demo"

    @classmethod
    def from_env(cls) -> "Settings":
        load_env_file()
        return cls(
            dify_base_url=os.getenv("DIFY_BASE_URL", "http://localhost").rstrip("/"),
            console_email=os.getenv("DIFY_CONSOLE_EMAIL", ""),
            console_password=os.getenv("DIFY_CONSOLE_PASSWORD", ""),
            primary_app_id=os.getenv("DIFY_PRIMARY_APP_ID", ""),
            dataset_id=os.getenv("DIFY_DATASET_ID", ""),
            primary_api_key=os.getenv("DIFY_PRIMARY_API_KEY", ""),
            fallback_app_id=os.getenv("DIFY_FALLBACK_APP_ID", ""),
            fallback_api_key=os.getenv("DIFY_FALLBACK_API_KEY", ""),
            ollama_base_url=os.getenv("OLLAMA_BASE_URL", "http://localhost:11434").rstrip("/"),
            ollama_chat_model=os.getenv("OLLAMA_CHAT_MODEL", "qwen3:4b"),
            ollama_embedding_model=os.getenv("OLLAMA_EMBEDDING_MODEL", "qwen3-embedding:0.6b"),
            api_host=os.getenv("SEKIRO_API_HOST", "127.0.0.1"),
            api_port=_int_env("SEKIRO_API_PORT", 8088),
            api_user=os.getenv("SEKIRO_API_USER", "sekiro-local-demo"),
        )

    def require_console(self) -> None:
        missing = []
        if not self.console_email:
            missing.append("DIFY_CONSOLE_EMAIL")
        if not self.console_password:
            missing.append("DIFY_CONSOLE_PASSWORD")
        if missing:
            raise RuntimeError(f"Missing console settings: {', '.join(missing)}")

    def require_runtime(self) -> None:
        missing = []
        if not self.primary_api_key:
            missing.append("DIFY_PRIMARY_API_KEY")
        if not self.fallback_api_key:
            missing.append("DIFY_FALLBACK_API_KEY")
        if missing:
            raise RuntimeError(
                "Missing application API keys: " + ", ".join(missing) + ". Run provision_ai_features.py first."
            )


def update_env_file(values: dict[str, str], path: Path | None = None) -> None:
    """Update selected .env keys while preserving comments and unrelated values."""
    env_path = path or ROOT / ".env"
    lines = env_path.read_text(encoding="utf-8-sig").splitlines() if env_path.exists() else []
    pending = dict(values)
    updated: list[str] = []
    for line in lines:
        stripped = line.strip()
        if stripped and not stripped.startswith("#") and "=" in line:
            key = line.split("=", 1)[0].strip()
            if key in pending:
                updated.append(f"{key}={pending.pop(key)}")
                continue
        updated.append(line)
    if pending and updated and updated[-1] != "":
        updated.append("")
    updated.extend(f"{key}={value}" for key, value in pending.items())
    env_path.write_text("\n".join(updated).rstrip() + "\n", encoding="utf-8")

