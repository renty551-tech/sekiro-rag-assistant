# -*- coding: utf-8 -*-
from __future__ import annotations

import json

from configure_sekiro_gpt_app import PRE_PROMPT, SUGGESTED_QUESTIONS
from sekiro_ai.config import Settings
from setup_sekiro_dify import DifyClient


SETTINGS = Settings.from_env()
APP_ID = SETTINGS.primary_app_id
PROVIDER = "langgenius/ollama/ollama"
MODEL = SETTINGS.ollama_chat_model


def main() -> None:
    client = DifyClient()
    client.login()
    app = client.request_json("GET", f"/console/api/apps/{APP_ID}")
    config = app["model_config"]

    config["model"] = {
        "provider": PROVIDER,
        "name": MODEL,
        "mode": "chat",
        "completion_params": {
            "temperature": 0.35,
            "top_p": 0.85,
            "num_predict": 900,
            "think": False,
            "stop": [],
        },
    }
    config["pre_prompt"] = PRE_PROMPT
    config["suggested_questions"] = SUGGESTED_QUESTIONS
    config["retriever_resource"] = {"enabled": True}
    config.setdefault("dataset_configs", {})["top_k"] = 6
    config["dataset_configs"]["score_threshold_enabled"] = False
    config["dataset_configs"]["score_threshold"] = 0
    config["dataset_configs"]["reranking_enabled"] = False

    for key in ["created_by", "created_at", "updated_by", "updated_at"]:
        config.pop(key, None)

    result = client.request_json("POST", f"/console/api/apps/{APP_ID}/model-config", config)
    print(json.dumps(result, ensure_ascii=False, indent=2))

    app = client.request_json("GET", f"/console/api/apps/{APP_ID}")
    model_config = app["model_config"]
    print(
        json.dumps(
            {
                "model": model_config["model"],
                "top_k": model_config["dataset_configs"]["top_k"],
                "pre_prompt_prefix": model_config["pre_prompt"][:80],
                "suggested_questions": model_config["suggested_questions"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
