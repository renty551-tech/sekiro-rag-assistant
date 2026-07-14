from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .clients import DifyAPIError, DifyConsoleClient
from .config import ROOT, Settings, update_env_file


FALLBACK_APP_NAME = "只狼影逝二度百科问答-本地Qwen"


def build_local_config(primary_config: dict[str, Any], settings: Settings) -> dict[str, Any]:
    config = dict(primary_config)
    config["model"] = {
        "provider": "langgenius/ollama/ollama",
        "name": settings.ollama_chat_model,
        "mode": "chat",
        "completion_params": {
            "temperature": 0.35,
            "top_p": 0.85,
            "num_predict": 900,
            "think": False,
            "stop": [],
        },
    }
    config["retriever_resource"] = {"enabled": True}
    config.setdefault("dataset_configs", {})["top_k"] = 6
    config["dataset_configs"]["score_threshold_enabled"] = False
    config["dataset_configs"]["score_threshold"] = 0
    config["dataset_configs"]["reranking_enabled"] = False
    return config


def provision() -> dict[str, Any]:
    settings = Settings.from_env()
    if not settings.primary_app_id or not settings.dataset_id:
        raise RuntimeError("DIFY_PRIMARY_APP_ID and DIFY_DATASET_ID are required")

    with DifyConsoleClient(settings) as client:
        primary = client.get_app(settings.primary_app_id)
        primary_key = client.ensure_api_key("apps", settings.primary_app_id)

        fallback = next((app for app in client.list_apps() if app.get("name") == FALLBACK_APP_NAME), None)
        if fallback is None:
            fallback = client.create_app(
                FALLBACK_APP_NAME,
                "本地 Qwen 备用应用，用于 API 限流或外部模型不可用时自动降级。",
            )
        fallback_id = str(fallback["id"])
        client.save_app_config(fallback_id, build_local_config(primary["model_config"], settings))
        fallback_key = client.ensure_api_key("apps", fallback_id)

        dataset_api_available = True
        try:
            dataset_key = client.ensure_api_key("datasets", settings.dataset_id)
        except DifyAPIError:
            # Dify 1.15.0 local RBAC may reject dataset key management; maintenance
            # scripts can still use the authenticated console retrieval endpoint.
            dataset_key = ""
            dataset_api_available = False

    update_env_file(
        {
            "DIFY_PRIMARY_API_KEY": primary_key,
            "DIFY_FALLBACK_APP_ID": fallback_id,
            "DIFY_FALLBACK_API_KEY": fallback_key,
            "DIFY_DATASET_API_KEY": dataset_key,
        }
    )
    state = {
        "primary_app_id": settings.primary_app_id,
        "fallback_app_id": fallback_id,
        "dataset_id": settings.dataset_id,
        "primary_api_key_configured": bool(primary_key),
        "fallback_api_key_configured": bool(fallback_key),
        "dataset_api_key_configured": bool(dataset_key),
        "dataset_api_available": dataset_api_available,
    }
    state_path = ROOT / "sekiro_upgrade_state.json"
    state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    return state


def main() -> None:
    print(json.dumps(provision(), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
