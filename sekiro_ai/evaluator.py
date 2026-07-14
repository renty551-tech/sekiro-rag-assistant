from __future__ import annotations

import argparse
import csv
import json
import math
import statistics
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from .clients import DifyAppClient, DifyConsoleClient, apply_grounding_guardrail, extract_sources
from .config import ROOT, Settings


DEFAULT_CASES = ROOT / "eval_cases.json"
REPORTS_DIR = ROOT / "reports"
REFUSAL_MARKERS = ["知识库中没有", "无法回答", "不属于", "只狼", "没有找到明确答案"]


def load_cases(path: Path = DEFAULT_CASES) -> list[dict[str, Any]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise ValueError("Evaluation cases must be a JSON list")
    return data


def term_coverage(text: str, expected_terms: list[str]) -> float:
    if not expected_terms:
        return 1.0
    normalized = text.casefold()
    hits = sum(1 for term in expected_terms if term.casefold() in normalized)
    return round(hits / len(expected_terms), 4)


def document_hit(document_names: list[str], expected_documents: list[str]) -> bool:
    if not expected_documents:
        return True
    return any(expected in actual for expected in expected_documents for actual in document_names)


def percentile(values: list[float], fraction: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = max(0, min(len(ordered) - 1, math.ceil(len(ordered) * fraction) - 1))
    return round(ordered[index], 2)


def summarize(results: list[dict[str, Any]]) -> dict[str, Any]:
    retrieval_rows = [row for row in results if row.get("retrieval_ok")]
    chat_rows = [row for row in results if row.get("chat_attempted")]
    chat_ok = [row for row in chat_rows if row.get("chat_ok")]
    answer_cases = [row for row in chat_ok if not row.get("should_refuse")]
    refusal_cases = [row for row in chat_ok if row.get("should_refuse")]
    latencies = [float(row["chat_latency_ms"]) for row in chat_ok]
    retrieval_latencies = [float(row["retrieval_latency_ms"]) for row in retrieval_rows]
    return {
        "case_count": len(results),
        "retrieval_success_rate": round(len(retrieval_rows) / len(results), 4) if results else 0,
        "retrieval_document_hit_rate": round(
            sum(bool(row.get("retrieval_document_hit")) for row in retrieval_rows) / len(retrieval_rows), 4
        ) if retrieval_rows else 0,
        "retrieval_term_coverage": round(
            statistics.fmean(float(row.get("retrieval_term_coverage", 0)) for row in retrieval_rows), 4
        ) if retrieval_rows else 0,
        "chat_success_rate": round(len(chat_ok) / len(chat_rows), 4) if chat_rows else None,
        "answer_term_coverage": round(
            statistics.fmean(float(row.get("answer_term_coverage", 0)) for row in answer_cases), 4
        ) if answer_cases else None,
        "citation_coverage": round(
            sum(bool(row.get("source_count")) for row in answer_cases) / len(answer_cases), 4
        ) if answer_cases else None,
        "refusal_accuracy": round(
            sum(bool(row.get("refusal_correct")) for row in refusal_cases) / len(refusal_cases), 4
        ) if refusal_cases else None,
        "retrieval_latency_p50_ms": percentile(retrieval_latencies, 0.50),
        "retrieval_latency_p95_ms": percentile(retrieval_latencies, 0.95),
        "chat_latency_p50_ms": percentile(latencies, 0.50),
        "chat_latency_p95_ms": percentile(latencies, 0.95),
    }


def evaluate(
    *,
    mode: str = "local",
    retrieval_only: bool = False,
    limit: int | None = None,
    category: str | None = None,
    search_method: str = "semantic_search",
    top_k: int = 6,
    score_threshold: float | None = None,
) -> dict[str, Any]:
    settings = Settings.from_env()
    cases = load_cases()
    if category:
        cases = [case for case in cases if case.get("category") == category]
    if limit:
        cases = cases[:limit]
    api_key = settings.fallback_api_key if mode == "local" else settings.primary_api_key
    app_client = None if retrieval_only else DifyAppClient(settings.dify_base_url, api_key)
    results: list[dict[str, Any]] = []

    with DifyConsoleClient(settings) as console:
        for index, case in enumerate(cases, 1):
            row: dict[str, Any] = {
                "id": case["id"],
                "category": case["category"],
                "question": case["question"],
                "should_refuse": bool(case.get("should_refuse")),
                "retrieval_ok": False,
                "chat_attempted": not retrieval_only,
                "chat_ok": False,
                "error": "",
            }
            try:
                retrieval = console.hit_test(
                    settings.dataset_id,
                    case["question"],
                    search_method=search_method,
                    top_k=top_k,
                    score_threshold=score_threshold,
                )
                records = retrieval.get("records") or []
                contents = []
                documents = []
                scores = []
                for record in records:
                    segment = record.get("segment") or {}
                    contents.append(str(segment.get("content") or ""))
                    documents.append(str((segment.get("document") or {}).get("name") or ""))
                    if record.get("score") is not None:
                        scores.append(float(record["score"]))
                row.update(
                    {
                        "retrieval_ok": True,
                        "retrieval_latency_ms": retrieval.get("latency_ms", 0),
                        "retrieved_documents": documents,
                        "retrieved_scores": scores,
                        "retrieval_document_hit": document_hit(documents, case.get("expected_documents") or []),
                        "retrieval_term_coverage": term_coverage(
                            "\n".join(contents), case.get("expected_terms") or []
                        ),
                    }
                )
            except Exception as exc:
                row["error"] = f"retrieval: {exc}"

            if app_client is not None:
                try:
                    answer_result = app_client.chat(
                        case["question"], user=f"sekiro-eval-{mode}-{index}"
                    )
                    raw_answer = str(answer_result.get("answer") or "")
                    answer, grounding_warnings = apply_grounding_guardrail(raw_answer, answer_result)
                    sources = extract_sources(answer_result)
                    refused = any(marker in answer for marker in REFUSAL_MARKERS)
                    row.update(
                        {
                            "chat_ok": True,
                            "answer": answer,
                            "chat_latency_ms": answer_result.get("latency_ms", 0),
                            "answer_term_coverage": term_coverage(answer, case.get("expected_terms") or []),
                            "source_count": len(sources),
                            "source_documents": [source.get("document_name") for source in sources],
                            "grounding_warning_count": len(grounding_warnings),
                            "answer_postprocessed": answer != raw_answer,
                            "refusal_correct": refused if case.get("should_refuse") else not refused,
                        }
                    )
                except Exception as exc:
                    row["error"] = (row["error"] + " | " if row["error"] else "") + f"chat: {exc}"
            results.append(row)
            print(f"[{index:02d}/{len(cases):02d}] {case['id']}: retrieval={row['retrieval_ok']} chat={row['chat_ok']}")

    report = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "configuration": {
            "mode": mode,
            "retrieval_only": retrieval_only,
            "search_method": search_method,
            "top_k": top_k,
            "score_threshold": score_threshold,
        },
        "summary": summarize(results),
        "results": results,
    }
    save_report(report)
    return report


def save_report(report: dict[str, Any]) -> dict[str, Path]:
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    base = REPORTS_DIR / f"rag_eval_{stamp}"
    json_path = base.with_suffix(".json")
    csv_path = base.with_suffix(".csv")
    md_path = base.with_suffix(".md")
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    rows = report["results"]
    fieldnames = sorted({key for row in rows for key in row}) if rows else []
    with csv_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow({key: json.dumps(value, ensure_ascii=False) if isinstance(value, (list, dict)) else value for key, value in row.items()})
    summary = report["summary"]

    def metric(value: float | None) -> str:
        return f"{value:.2%}" if value is not None else "未测试"

    lines = [
        "# 只狼 RAG 自动评测报告",
        "",
        f"- 生成时间：{report['generated_at']}",
        f"- 配置：`{json.dumps(report['configuration'], ensure_ascii=False)}`",
        f"- 用例数：{summary['case_count']}",
        f"- 检索文档命中率：{summary['retrieval_document_hit_rate']:.2%}",
        f"- 检索关键词覆盖率：{summary['retrieval_term_coverage']:.2%}",
        f"- 检索延迟 P50/P95：{summary['retrieval_latency_p50_ms']} / {summary['retrieval_latency_p95_ms']} ms",
    ]
    if summary["chat_success_rate"] is not None:
        lines.extend(
            [
                f"- 问答成功率：{metric(summary['chat_success_rate'])}",
                f"- 答案关键词覆盖率：{metric(summary['answer_term_coverage'])}",
                f"- 来源引用覆盖率：{metric(summary['citation_coverage'])}",
                f"- 越界问题拒答准确率：{metric(summary['refusal_accuracy'])}",
                f"- 问答延迟 P50/P95：{summary['chat_latency_p50_ms']} / {summary['chat_latency_p95_ms']} ms",
            ]
        )
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {"json": json_path, "csv": csv_path, "markdown": md_path}


def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluate Sekiro RAG retrieval and answers")
    parser.add_argument("--mode", choices=["primary", "local"], default="local")
    parser.add_argument("--retrieval-only", action="store_true")
    parser.add_argument("--limit", type=int)
    parser.add_argument("--category")
    parser.add_argument(
        "--search-method",
        choices=["semantic_search", "full_text_search", "hybrid_search"],
        default="semantic_search",
    )
    parser.add_argument("--top-k", type=int, default=6)
    parser.add_argument("--score-threshold", type=float)
    args = parser.parse_args()
    report = evaluate(
        mode=args.mode,
        retrieval_only=args.retrieval_only,
        limit=args.limit,
        category=args.category,
        search_method=args.search_method,
        top_k=args.top_k,
        score_threshold=args.score_threshold,
    )
    print(json.dumps(report["summary"], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
