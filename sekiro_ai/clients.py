from __future__ import annotations

import base64
from functools import lru_cache
import json
import mimetypes
import re
import time
import uuid
from pathlib import Path
from typing import Any, Iterator

import httpx

from .config import ROOT, Settings


class DifyAPIError(RuntimeError):
    def __init__(self, message: str, status_code: int | None = None, payload: Any = None) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.payload = payload


class DifyConsoleClient:
    """Authenticated client for local Dify maintenance APIs."""

    def __init__(self, settings: Settings, timeout: float = 240.0) -> None:
        settings.require_console()
        self.settings = settings
        self.client = httpx.Client(base_url=settings.dify_base_url, timeout=timeout, follow_redirects=True)

    def close(self) -> None:
        self.client.close()

    def __enter__(self) -> "DifyConsoleClient":
        self.login()
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def _headers(self) -> dict[str, str]:
        headers = {"Accept": "application/json"}
        csrf = self.client.cookies.get("csrf_token")
        if csrf:
            headers["X-CSRF-Token"] = csrf
        return headers

    def login(self) -> None:
        encoded = base64.b64encode(self.settings.console_password.encode("utf-8")).decode("ascii")
        response = self.client.post(
            "/console/api/login",
            json={"email": self.settings.console_email, "password": encoded, "remember_me": True},
        )
        data = self._decode(response)
        if data.get("result") != "success":
            raise DifyAPIError("Dify console login failed", response.status_code, data)

    def request_json(self, method: str, path: str, payload: Any = None) -> Any:
        response = self.client.request(method, path, json=payload, headers=self._headers())
        return self._decode(response)

    @staticmethod
    def _decode(response: httpx.Response) -> Any:
        try:
            data = response.json() if response.content else None
        except ValueError:
            data = response.text[:2000]
        if response.is_error:
            raise DifyAPIError(
                f"Dify request failed: HTTP {response.status_code}", response.status_code, data
            )
        return data

    def upload_file(self, path: Path) -> dict[str, Any]:
        mime = mimetypes.guess_type(path.name)[0] or "text/markdown"
        with path.open("rb") as handle:
            response = self.client.post(
                "/console/api/files/upload",
                data={"source": "datasets"},
                files={"file": (path.name, handle, mime)},
                headers=self._headers(),
            )
        return self._decode(response)

    def list_apps(self) -> list[dict[str, Any]]:
        result = self.request_json("GET", "/console/api/apps?page=1&limit=100")
        return list(result.get("data") or [])

    def get_app(self, app_id: str) -> dict[str, Any]:
        return self.request_json("GET", f"/console/api/apps/{app_id}")

    def create_app(self, name: str, description: str) -> dict[str, Any]:
        return self.request_json(
            "POST", "/console/api/apps", {"name": name, "mode": "chat", "description": description}
        )

    def save_app_config(self, app_id: str, config: dict[str, Any]) -> Any:
        sanitized = dict(config)
        for key in ("created_by", "created_at", "updated_by", "updated_at"):
            sanitized.pop(key, None)
        return self.request_json("POST", f"/console/api/apps/{app_id}/model-config", sanitized)

    def ensure_api_key(self, resource_type: str, resource_id: str) -> str:
        if resource_type not in {"apps", "datasets"}:
            raise ValueError("resource_type must be 'apps' or 'datasets'")
        path = f"/console/api/{resource_type}/{resource_id}/api-keys"
        result = self.request_json("GET", path)
        keys = list(result.get("data") or [])
        if not keys:
            created = self.request_json("POST", path)
            return str(created["token"])
        return str(keys[0]["token"])

    def list_documents(self, dataset_id: str) -> list[dict[str, Any]]:
        page = 1
        documents: list[dict[str, Any]] = []
        while True:
            result = self.request_json(
                "GET", f"/console/api/datasets/{dataset_id}/documents?page={page}&limit=100&fetch=true"
            )
            documents.extend(result.get("data") or [])
            if not result.get("has_more"):
                return documents
            page += 1

    def hit_test(
        self,
        dataset_id: str,
        query: str,
        *,
        search_method: str = "semantic_search",
        top_k: int = 6,
        score_threshold: float | None = None,
        vector_weight: float = 0.7,
    ) -> dict[str, Any]:
        threshold_enabled = score_threshold is not None
        retrieval: dict[str, Any] = {
            "search_method": search_method,
            "reranking_enable": False,
            "reranking_model": {"reranking_provider_name": "", "reranking_model_name": ""},
            "top_k": top_k,
            "score_threshold_enabled": threshold_enabled,
            "score_threshold": score_threshold or 0,
        }
        if search_method == "hybrid_search":
            retrieval["reranking_mode"] = "weighted_score"
            retrieval["weights"] = {
                "weight_type": "customized",
                "vector_setting": {
                    "vector_weight": vector_weight,
                    "embedding_provider_name": "langgenius/ollama/ollama",
                    "embedding_model_name": self.settings.ollama_embedding_model,
                },
                "keyword_setting": {"keyword_weight": round(1 - vector_weight, 4)},
            }
        started = time.perf_counter()
        result = self.request_json(
            "POST",
            f"/console/api/datasets/{dataset_id}/hit-testing",
            {"query": query, "retrieval_model": retrieval},
        )
        result["latency_ms"] = round((time.perf_counter() - started) * 1000, 2)
        return result

    def update_document_by_file(self, dataset_id: str, document_id: str, path: Path) -> dict[str, Any]:
        uploaded = self.upload_file(path)
        payload = self._document_payload(uploaded["id"])
        payload["original_document_id"] = document_id
        return self.request_json("POST", f"/console/api/datasets/{dataset_id}/documents", payload)

    def create_document_by_file(self, dataset_id: str, path: Path) -> dict[str, Any]:
        uploaded = self.upload_file(path)
        return self.request_json(
            "POST", f"/console/api/datasets/{dataset_id}/documents", self._document_payload(uploaded["id"])
        )

    def _document_payload(self, file_id: str) -> dict[str, Any]:
        return {
            "data_source": {
                "info_list": {
                    "data_source_type": "upload_file",
                    "file_info_list": {"file_ids": [file_id]},
                }
            },
            "indexing_technique": "high_quality",
            "embedding_model": self.settings.ollama_embedding_model,
            "embedding_model_provider": "langgenius/ollama/ollama",
            "doc_form": "text_model",
            "doc_language": "Chinese",
            "process_rule": {"mode": "automatic"},
            "duplicate": True,
        }


class DifyAppClient:
    """Client for a published Dify application API."""

    def __init__(self, base_url: str, api_key: str, timeout: float = 240.0) -> None:
        if not api_key:
            raise ValueError("Dify app API key is empty")
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.timeout = timeout

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}

    def chat(
        self,
        query: str,
        *,
        user: str,
        conversation_id: str | None = None,
        inputs: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        payload = {
            "inputs": inputs or {},
            "query": query,
            "response_mode": "blocking",
            "conversation_id": conversation_id or "",
            "user": user,
            "files": [],
        }
        started = time.perf_counter()
        with httpx.Client(timeout=self.timeout) as client:
            response = client.post(f"{self.base_url}/v1/chat-messages", headers=self._headers(), json=payload)
        data = self._decode(response)
        data["latency_ms"] = round((time.perf_counter() - started) * 1000, 2)
        return data

    def stream_chat(
        self,
        query: str,
        *,
        user: str,
        conversation_id: str | None = None,
        inputs: dict[str, Any] | None = None,
    ) -> Iterator[dict[str, Any]]:
        payload = {
            "inputs": inputs or {},
            "query": query,
            "response_mode": "streaming",
            "conversation_id": conversation_id or "",
            "user": user,
            "files": [],
        }
        with httpx.Client(timeout=self.timeout) as client:
            with client.stream(
                "POST", f"{self.base_url}/v1/chat-messages", headers=self._headers(), json=payload
            ) as response:
                if response.is_error:
                    response.read()
                    self._decode(response)
                for line in response.iter_lines():
                    if not line or not line.startswith("data:"):
                        continue
                    raw = line[5:].strip()
                    if raw == "[DONE]":
                        break
                    try:
                        yield json.loads(raw)
                    except json.JSONDecodeError:
                        yield {"event": "raw", "data": raw}

    @staticmethod
    def _decode(response: httpx.Response) -> dict[str, Any]:
        try:
            data = response.json()
        except ValueError:
            data = {"message": response.text[:2000]}
        if response.is_error:
            message = data.get("message") or data.get("code") or f"HTTP {response.status_code}"
            raise DifyAPIError(str(message), response.status_code, data)
        if not isinstance(data, dict):
            raise DifyAPIError("Unexpected Dify response", response.status_code, data)
        return data


SOURCE_URL_RE = re.compile(r"https://api\.xiaoheihe\.cn/wiki/get_article_for_app/\?[^\s)]+")
ARTICLE_ID_RE = re.compile(r"(?:词条\s*ID|article_id)[：:=\s]+(\d+)", re.IGNORECASE)
PERCENT_RE = re.compile(r"\d+(?:\.\d+)?%")
DOMAIN_CORRECTIONS = {
    "被雷击中后立即起跳": "看到雷击动作后先起跳，在空中被雷击中后于落地前按攻击键",
    "落地瞬间按攻击键": "落地前按攻击键",
    "雷反是唯一有效应对方式": "雷反是高收益的主要应对方式",
    "避免误操作导致游戏卡死": "避免采用错误阶段的打法",
    "保持距离：避免贴身": "保持近身压制：以砍一两刀后弹反的节奏应对",
    "全程以\"雷反\"为主，闪避为辅": "常规交锋以弹反和近身压制为主，出现雷击时优先雷反",
}


@lru_cache(maxsize=1)
def _source_catalog() -> list[dict[str, str]]:
    manifest_path = ROOT / "sekiro_kb" / "manifest.json"
    if not manifest_path.exists():
        return []
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    catalog = []
    for entry in manifest.get("entries") or []:
        names = {str(entry.get("name") or "").strip(), str(entry.get("title") or "").strip()}
        for name in names:
            if len(name) >= 2:
                catalog.append(
                    {
                        "name": name,
                        "url": str(entry.get("url") or ""),
                        "article_id": str(entry.get("article_id") or ""),
                        "block": str(entry.get("block") or ""),
                    }
                )
    return sorted(catalog, key=lambda item: len(item["name"]), reverse=True)


def extract_sources(response: dict[str, Any]) -> list[dict[str, Any]]:
    metadata = response.get("metadata") or {}
    resources = metadata.get("retriever_resources") or response.get("retriever_resources") or []
    sources: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    seen_citations: set[tuple[str, str]] = set()
    for resource in resources:
        content = str(resource.get("content") or "")
        document_name = str(resource.get("document_name") or resource.get("document") or "")
        segment_id = str(resource.get("segment_id") or resource.get("id") or "")
        key = (document_name, segment_id)
        if key in seen:
            continue
        seen.add(key)
        url_match = SOURCE_URL_RE.search(content)
        id_match = ARTICLE_ID_RE.search(content)
        category = re.sub(r"^\d+_", "", document_name).removesuffix(".md")
        citation_text = re.split(r"\n(?:Boss|招式分析|有帮助|问题反馈)\b", content, maxsplit=1)[0][:260]
        matches = [
            item
            for item in _source_catalog()
            if item.get("block") == category and item["name"] in citation_text
        ]
        matches.sort(key=lambda item: len(item["name"]), reverse=True)
        catalog_match = matches[0] if matches else None
        source_url = url_match.group(0) if url_match else (catalog_match or {}).get("url") or None
        article_id = id_match.group(1) if id_match else (catalog_match or {}).get("article_id") or None
        citation_key = (source_url or document_name, article_id or segment_id)
        if citation_key in seen_citations:
            continue
        seen_citations.add(citation_key)
        sources.append(
            {
                "document_name": document_name,
                "segment_id": segment_id,
                "score": resource.get("score"),
                "content": content[:600],
                "source_url": source_url,
                "article_id": article_id,
            }
        )
    return sources


def apply_grounding_guardrail(answer: str, response: dict[str, Any]) -> tuple[str, list[dict[str, str]]]:
    """Remove unsupported exact percentages while preserving qualitative advice."""
    metadata = response.get("metadata") or {}
    resources = metadata.get("retriever_resources") or response.get("retriever_resources") or []
    evidence = "\n".join(str(item.get("content") or "") for item in resources)
    warnings: list[dict[str, str]] = []
    cleaned = answer
    ambiguity_patterns = [
        r"第三阶段\s*[（(]结局战[）)]",
        r"第三阶段(?:作为|是)结局战",
    ]
    for pattern in ambiguity_patterns:
        if not re.search(pattern, cleaned):
            continue
        cleaned = re.sub(pattern, "第三阶段（天守阁巴之雷阶段）", cleaned)
        warnings.append(
            {
                "type": "entity_disambiguation",
                "claim": "第三阶段=结局战",
                "message": "已将弦一郎的战斗阶段与剧情中的第三次遭遇进行消歧。",
            }
        )
    for risky, correction in DOMAIN_CORRECTIONS.items():
        if risky not in cleaned:
            continue
        cleaned = cleaned.replace(risky, correction)
        warnings.append(
            {
                "type": "domain_correction",
                "claim": risky,
                "message": "已按知识库中的战斗机制校正表述。",
            }
        )
    for claim in dict.fromkeys(PERCENT_RE.findall(answer)):
        if claim in evidence:
            continue
        warnings.append(
            {
                "type": "unsupported_percentage",
                "claim": claim,
                "message": "该精确比例未出现在检索到的知识片段中，已改为定性描述。",
            }
        )
        escaped = re.escape(claim)
        cleaned = re.sub(rf"血量\s*低于\s*{escaped}(?:\s*时)?", "血量较低时", cleaned)
        cleaned = re.sub(rf"血量\s*高于\s*{escaped}(?:\s*时)?", "血量较高时", cleaned)
        cleaned = re.sub(rf"血量\s*(?:保持在|维持在)\s*{escaped}(?:\s*以上)?", "保持较高血量", cleaned)
        cleaned = re.sub(rf"(?:保持|维持)(?:在)?\s*{escaped}\s*(?:以上|以下)?\s*血量", "保持较高血量", cleaned)
        cleaned = cleaned.replace(claim, "知识库未提供具体比例")
    return cleaned, warnings
