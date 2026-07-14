# -*- coding: utf-8 -*-
from __future__ import annotations

import argparse
import base64
import json
import mimetypes
import sys
import time
import uuid
from http.cookiejar import CookieJar
from pathlib import Path
from typing import Any
from urllib import error, request

from sekiro_ai.config import Settings


SETTINGS = Settings.from_env()
BASE_URL = SETTINGS.dify_base_url
EMAIL = SETTINGS.console_email
PASSWORD = SETTINGS.console_password

KB_DIR = SETTINGS.root / "sekiro_kb" / "docs"
STATE_PATH = SETTINGS.root / "sekiro_dify_result.json"

DATASET_NAME = "只狼影逝二度全百科知识库"
APP_NAME = "只狼影逝二度百科问答"
PROVIDER = "langgenius/ollama/ollama"
LLM_MODEL = SETTINGS.ollama_chat_model
EMBEDDING_MODEL = SETTINGS.ollama_embedding_model


def configure_stdout() -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass


class DifyClient:
    def __init__(self) -> None:
        self.cookies = CookieJar()
        self.opener = request.build_opener(request.HTTPCookieProcessor(self.cookies))

    def csrf_token(self) -> str | None:
        for cookie in self.cookies:
            if cookie.name == "csrf_token":
                return cookie.value
        return None

    def headers(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        headers = {"Accept": "application/json"}
        csrf = self.csrf_token()
        if csrf:
            headers["X-CSRF-Token"] = csrf
        if extra:
            headers.update(extra)
        return headers

    def request_json(self, method: str, path: str, payload: dict[str, Any] | None = None) -> Any:
        data = None
        headers = self.headers()
        if payload is not None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = request.Request(BASE_URL + path, data=data, headers=headers, method=method)
        try:
            with self.opener.open(req, timeout=240) as response:
                body = response.read()
        except error.HTTPError as exc:
            body = exc.read()
            raise RuntimeError(f"{method} {path} failed: HTTP {exc.code}: {body[:3000]!r}") from exc
        if not body:
            return None
        return json.loads(body.decode("utf-8"))

    def login(self) -> None:
        if not EMAIL or not PASSWORD:
            raise RuntimeError("DIFY_CONSOLE_EMAIL and DIFY_CONSOLE_PASSWORD must be set in .env")
        encoded_password = base64.b64encode(PASSWORD.encode("utf-8")).decode("ascii")
        result = self.request_json(
            "POST",
            "/console/api/login",
            {"email": EMAIL, "password": encoded_password, "remember_me": True},
        )
        if result.get("result") != "success":
            raise RuntimeError(f"Login failed: {result}")

    def upload_file(self, path: Path) -> dict[str, Any]:
        boundary = "----CodexBoundary" + uuid.uuid4().hex
        mime_type = mimetypes.guess_type(str(path))[0] or "text/markdown"
        chunks: list[bytes] = []
        chunks.append(
            f"--{boundary}\r\n"
            'Content-Disposition: form-data; name="source"\r\n'
            "\r\n"
            "datasets\r\n".encode("utf-8")
        )
        chunks.append(
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="file"; filename="{path.name}"\r\n'
            f"Content-Type: {mime_type}\r\n"
            "\r\n".encode("utf-8")
        )
        chunks.append(path.read_bytes())
        chunks.append(b"\r\n")
        chunks.append(f"--{boundary}--\r\n".encode("utf-8"))

        req = request.Request(
            BASE_URL + "/console/api/files/upload",
            data=b"".join(chunks),
            headers=self.headers({"Content-Type": f"multipart/form-data; boundary={boundary}"}),
            method="POST",
        )
        try:
            with self.opener.open(req, timeout=240) as response:
                body = response.read()
        except error.HTTPError as exc:
            body = exc.read()
            raise RuntimeError(f"Upload failed for {path.name}: HTTP {exc.code}: {body[:2000]!r}") from exc
        return json.loads(body.decode("utf-8"))


def load_state() -> dict[str, Any]:
    if not STATE_PATH.exists():
        return {}
    return json.loads(STATE_PATH.read_text(encoding="utf-8"))


def save_state(state: dict[str, Any]) -> None:
    STATE_PATH.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def build_dataset_payload(file_ids: list[str]) -> dict[str, Any]:
    return {
        "data_source": {
            "info_list": {
                "data_source_type": "upload_file",
                "file_info_list": {"file_ids": file_ids},
            }
        },
        "indexing_technique": "high_quality",
        "embedding_model": EMBEDDING_MODEL,
        "embedding_model_provider": PROVIDER,
        "doc_form": "text_model",
        "doc_language": "Chinese",
        "duplicate": True,
        "process_rule": {"mode": "automatic"},
        "retrieval_model": {
            "search_method": "semantic_search",
            "reranking_enable": False,
            "reranking_model": {"reranking_provider_name": "", "reranking_model_name": ""},
            "top_k": 2,
            "score_threshold_enabled": False,
            "score_threshold": 0,
        },
    }


def build_app_config(dataset_id: str) -> dict[str, Any]:
    prompt = (
        "你是《只狼：影逝二度》百科问答助手。请优先根据已绑定知识库回答，"
        "覆盖本体与知识库中包含的地图、剧情、人物、敌人、BOSS、精英敌人、技能、忍义手、"
        "材料、消耗品、书信、成就、结局、收集、攻略、背景故事、MOD 等全部主题。\n\n"
        "回答要求：\n"
        "1. 打法、路线、获取方式和结局条件要给出清晰步骤。\n"
        "2. 涉及 MOD 内容时，明确说明这是 MOD 内容，不要和本体混淆。\n"
        "3. 默认把答案控制在 300 字以内，用户明确要求详细时再展开。\n"
        "4. 知识库没有明确答案时，直接说“知识库中没有找到明确答案”，不要编造。\n"
        "5. 不输出思考过程，不输出 <think> 标签。"
    )
    return {
        "model": {
            "provider": PROVIDER,
            "name": LLM_MODEL,
            "completion_params": {
                "temperature": 0.35,
                "top_p": 0.85,
                "num_predict": 320,
                "think": False,
                "stop": [],
            },
        },
        "prompt_type": "simple",
        "pre_prompt": prompt,
        "dataset_configs": {
            "retrieval_model": "multiple",
            "datasets": {
                "strategy": "router",
                "datasets": [{"dataset": {"enabled": True, "id": dataset_id}}],
            },
            "top_k": 2,
            "score_threshold_enabled": False,
            "score_threshold": 0,
            "reranking_enabled": False,
            "reranking_mode": "reranking_model",
            "metadata_filtering_mode": "disabled",
        },
        "opening_statement": "可以问我《只狼：影逝二度》的打法、收集、剧情、道具、敌人、技能、MOD 或背景故事。",
        "suggested_questions": [
            "苇名弦一郎怎么打？",
            "龙之还乡结局怎么达成？",
            "源之琉璃怎么获得？",
        ],
        "suggested_questions_after_answer": {"enabled": False},
        "speech_to_text": {"enabled": False},
        "text_to_speech": {"enabled": False},
        "retriever_resource": {"enabled": True},
        "more_like_this": {"enabled": False},
        "sensitive_word_avoidance": {"enabled": False, "configs": []},
        "agent_mode": {"enabled": False, "tools": [], "strategy": "router"},
        "user_input_form": [],
        "file_upload": {
            "image": {
                "enabled": False,
                "number_limits": 3,
                "transfer_methods": ["local_file", "remote_url"],
            },
            "enabled": False,
            "allowed_file_types": [],
            "allowed_file_extensions": [],
            "allowed_file_upload_methods": ["local_file", "remote_url"],
            "number_limits": 3,
        },
    }


def create_all() -> dict[str, Any]:
    files = sorted(KB_DIR.glob("*.md"))
    if not files:
        raise RuntimeError(f"No Markdown files found in {KB_DIR}")

    client = DifyClient()
    client.login()
    print("已登录 Dify")

    uploaded = []
    for index, path in enumerate(files, start=1):
        file_info = client.upload_file(path)
        uploaded.append({"path": str(path), "id": file_info["id"], "name": file_info["name"], "size": file_info["size"]})
        print(f"已上传 {index:02d}/{len(files)}: {path.name} -> {file_info['id']}")

    dataset_result = client.request_json("POST", "/console/api/datasets/init", build_dataset_payload([f["id"] for f in uploaded]))
    dataset = dataset_result["dataset"]
    dataset_id = dataset["id"]
    batch = dataset_result["batch"]
    print(f"已创建知识库: {dataset_id}, batch={batch}")

    client.request_json(
        "PATCH",
        f"/console/api/datasets/{dataset_id}",
        {
            "name": DATASET_NAME,
            "description": "基于小黑盒《只狼：影逝二度》百科全量栏目整理的本地问答知识库。",
            "retrieval_model": build_dataset_payload([])["retrieval_model"],
        },
    )
    print(f"已重命名知识库: {DATASET_NAME}")

    app = client.request_json(
        "POST",
        "/console/api/apps",
        {
            "name": APP_NAME,
            "mode": "chat",
            "description": "基于小黑盒只狼百科全量知识库的本地问答机器人。",
        },
    )
    app_id = app["id"]
    print(f"已创建应用: {app_id}")

    config_result = client.request_json("POST", f"/console/api/apps/{app_id}/model-config", build_app_config(dataset_id))
    print(f"已绑定模型和知识库: {config_result}")

    state = {
        "dataset_name": DATASET_NAME,
        "dataset_id": dataset_id,
        "batch": batch,
        "app_name": APP_NAME,
        "app_id": app_id,
        "uploaded_files": uploaded,
        "created_at": int(time.time()),
        "console_url": f"{BASE_URL}/app/{app_id}/configuration",
        "debug_url": f"{BASE_URL}/app/{app_id}/overview",
    }
    save_state(state)
    return state


def status_once() -> dict[str, Any]:
    state = load_state()
    dataset_id = state.get("dataset_id")
    batch = state.get("batch")
    if not dataset_id or not batch:
        raise RuntimeError(f"Missing dataset_id/batch in {STATE_PATH}")
    client = DifyClient()
    client.login()
    result = client.request_json("GET", f"/console/api/datasets/{dataset_id}/batch/{batch}/indexing-status")
    docs = result.get("data", [])
    counts: dict[str, int] = {}
    errors = []
    total_segments = 0
    completed_segments = 0
    for doc in docs:
        status = doc.get("indexing_status") or "unknown"
        counts[status] = counts.get(status, 0) + 1
        total_segments += int(doc.get("total_segments") or 0)
        completed_segments += int(doc.get("completed_segments") or 0)
        if doc.get("error"):
            errors.append({"id": doc.get("id"), "error": doc.get("error")})
    summary = {
        "document_count": len(docs),
        "counts": counts,
        "completed_segments": completed_segments,
        "total_segments": total_segments,
        "errors": errors,
    }
    state["last_indexing_status"] = summary
    save_state(state)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return summary


def is_finished(summary: dict[str, Any]) -> bool:
    counts = summary.get("counts", {})
    if counts.get("error") or counts.get("paused"):
        return True
    if not counts:
        return False
    unfinished = {k: v for k, v in counts.items() if k not in {"completed", "indexed"}}
    return not unfinished


def wait_status(max_seconds: int) -> dict[str, Any]:
    deadline = time.time() + max_seconds
    while True:
        summary = status_once()
        if is_finished(summary):
            return summary
        if time.time() >= deadline:
            return summary
        time.sleep(15)


def test_chat(question: str) -> dict[str, Any]:
    state = load_state()
    app_id = state.get("app_id")
    if not app_id:
        raise RuntimeError(f"Missing app_id in {STATE_PATH}")
    client = DifyClient()
    client.login()
    payload = {
        "inputs": {},
        "query": question,
        "response_mode": "blocking",
        "conversation_id": None,
        "parent_message_id": None,
        "files": [],
    }
    result = client.request_json("POST", f"/console/api/apps/{app_id}/chat-messages", payload)
    print(json.dumps(result, ensure_ascii=False, indent=2)[:6000])
    return result


def configure_existing_app() -> dict[str, Any]:
    state = load_state()
    app_id = state.get("app_id")
    dataset_id = state.get("dataset_id")
    if not app_id or not dataset_id:
        raise RuntimeError(f"Missing app_id/dataset_id in {STATE_PATH}")
    client = DifyClient()
    client.login()
    result = client.request_json("POST", f"/console/api/apps/{app_id}/model-config", build_app_config(dataset_id))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return result


def main() -> None:
    configure_stdout()
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["create", "status", "wait", "test", "configure"])
    parser.add_argument("--seconds", type=int, default=600)
    parser.add_argument("--question", default="苇名弦一郎怎么打？")
    args = parser.parse_args()

    if args.command == "create":
        state = create_all()
        print(json.dumps(state, ensure_ascii=False, indent=2))
    elif args.command == "status":
        status_once()
    elif args.command == "wait":
        wait_status(args.seconds)
    elif args.command == "test":
        test_chat(args.question)
    elif args.command == "configure":
        configure_existing_app()


if __name__ == "__main__":
    main()
