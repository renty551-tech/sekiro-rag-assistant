from __future__ import annotations

import argparse
import hashlib
import json
import re
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any

from .clients import DifyConsoleClient
from .config import ROOT, Settings


DOCS_DIR = ROOT / "sekiro_kb" / "docs"
MANIFEST_PATH = ROOT / "sekiro_kb" / "manifest.json"
STATE_PATH = ROOT / "data" / "kb_sync_state.json"
REPORTS_DIR = ROOT / "reports"
SOURCE_RE = re.compile(r"https://api\.xiaoheihe\.cn/wiki/get_article_for_app/\?[^\s)]+")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def document_hashes() -> dict[str, str]:
    return {path.name: sha256_file(path) for path in sorted(DOCS_DIR.glob("*.md"))}


def load_state() -> dict[str, Any]:
    if not STATE_PATH.exists():
        return {"documents": {}}
    return json.loads(STATE_PATH.read_text(encoding="utf-8"))


def save_state(hashes: dict[str, str]) -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    STATE_PATH.write_text(
        json.dumps(
            {"updated_at": datetime.now().isoformat(timespec="seconds"), "documents": hashes},
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )


def build_quality_report() -> dict[str, Any]:
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    entries = manifest.get("entries") or []
    article_ids = [str(entry.get("article_id") or "") for entry in entries if entry.get("article_id")]
    duplicates = sorted(article_id for article_id, count in Counter(article_ids).items() if count > 1)
    failed = [entry for entry in entries if entry.get("error")]
    short = [entry for entry in entries if int(entry.get("chars") or 0) < 80]
    docs = []
    total_sources = 0
    for path in sorted(DOCS_DIR.glob("*.md")):
        text = path.read_text(encoding="utf-8")
        sources = SOURCE_RE.findall(text)
        total_sources += len(sources)
        docs.append(
            {
                "name": path.name,
                "characters": len(text),
                "headings": len(re.findall(r"(?m)^#{1,4}\s+", text)),
                "source_links": len(sources),
                "sha256": sha256_file(path),
            }
        )
    return {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "entry_count": len(entries),
        "document_count": len(docs),
        "source_link_count": total_sources,
        "duplicate_article_ids": duplicates,
        "failed_entry_count": len(failed),
        "failed_entries": [
            {"name": entry.get("name"), "article_id": entry.get("article_id"), "error": entry.get("error")}
            for entry in failed[:100]
        ],
        "short_entry_count": len(short),
        "short_entries": [
            {"name": entry.get("name"), "article_id": entry.get("article_id"), "chars": entry.get("chars")}
            for entry in short[:100]
        ],
        "documents": docs,
    }


def detect_changes(previous: dict[str, str], current: dict[str, str]) -> dict[str, list[str]]:
    return {
        "new": sorted(name for name in current if name not in previous),
        "changed": sorted(name for name in current if name in previous and current[name] != previous[name]),
        "removed": sorted(name for name in previous if name not in current),
    }


def sync(*, initialize: bool = False, push: bool = False) -> dict[str, Any]:
    settings = Settings.from_env()
    previous = load_state().get("documents") or {}
    current = document_hashes()
    changes = detect_changes(previous, current)
    actions: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []

    if push:
        with DifyConsoleClient(settings) as client:
            remote_documents = {str(item.get("name")): item for item in client.list_documents(settings.dataset_id)}
            for name in changes["new"] + changes["changed"]:
                path = DOCS_DIR / name
                try:
                    remote = remote_documents.get(name)
                    if remote:
                        result = client.update_document_by_file(settings.dataset_id, str(remote["id"]), path)
                        action = "updated"
                    else:
                        result = client.create_document_by_file(settings.dataset_id, path)
                        action = "created"
                    actions.append({"document": name, "action": action, "batch": result.get("batch")})
                except Exception as exc:
                    errors.append({"document": name, "error": str(exc)})

    quality = build_quality_report()
    report = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "mode": "initialize" if initialize else "push" if push else "check",
        "changes": changes,
        "actions": actions,
        "errors": errors,
        "quality": quality,
        "note": "Removed local files are reported but never deleted from Dify automatically.",
    }
    if initialize or (push and not errors):
        save_state(current)
    save_sync_report(report)
    return report


def save_sync_report(report: dict[str, Any]) -> None:
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    json_path = REPORTS_DIR / f"kb_sync_{stamp}.json"
    md_path = REPORTS_DIR / f"kb_sync_{stamp}.md"
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    changes = report["changes"]
    quality = report["quality"]
    lines = [
        "# 只狼知识库增量同步与质量报告",
        "",
        f"- 生成时间：{report['generated_at']}",
        f"- 运行模式：{report['mode']}",
        f"- 新增文档：{len(changes['new'])}",
        f"- 修改文档：{len(changes['changed'])}",
        f"- 删除文档：{len(changes['removed'])}（仅报告，不自动删除）",
        f"- 知识词条：{quality['entry_count']}",
        f"- Markdown 文档：{quality['document_count']}",
        f"- 可追溯来源链接：{quality['source_link_count']}",
        f"- 抓取失败词条：{quality['failed_entry_count']}",
        f"- 过短词条：{quality['short_entry_count']}",
        f"- 重复文章 ID：{len(quality['duplicate_article_ids'])}",
        "",
        "## 发生变化的文档",
        "",
    ]
    for kind in ("new", "changed", "removed"):
        lines.append(f"- {kind}: {', '.join(changes[kind]) if changes[kind] else '无'}")
    if report["errors"]:
        lines.extend(["", "## 同步错误", ""])
        lines.extend(f"- {item['document']}: {item['error']}" for item in report["errors"])
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="Incrementally sync Sekiro Markdown documents to Dify")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--initialize", action="store_true", help="Create a hash baseline without uploading")
    mode.add_argument("--push", action="store_true", help="Upload only new or changed documents")
    args = parser.parse_args()
    report = sync(initialize=args.initialize, push=args.push)
    print(
        json.dumps(
            {
                "mode": report["mode"],
                "changes": report["changes"],
                "actions": report["actions"],
                "errors": report["errors"],
                "quality_summary": {
                    key: report["quality"][key]
                    for key in ("entry_count", "document_count", "source_link_count", "failed_entry_count", "short_entry_count")
                },
            },
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()

