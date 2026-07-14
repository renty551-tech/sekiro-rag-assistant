from __future__ import annotations

import argparse
import json
import statistics
from datetime import datetime
from pathlib import Path
from typing import Any

from .clients import DifyConsoleClient
from .config import ROOT, Settings
from .evaluator import document_hit, load_cases, term_coverage


def run_experiments(limit: int | None = None) -> dict[str, Any]:
    settings = Settings.from_env()
    cases = [case for case in load_cases() if not case.get("should_refuse")]
    if limit:
        cases = cases[:limit]
    configurations = [
        {"search_method": method, "top_k": top_k}
        for method in ("semantic_search", "full_text_search", "hybrid_search")
        for top_k in (3, 6, 9)
    ]
    results = []
    with DifyConsoleClient(settings) as client:
        for config in configurations:
            case_rows = []
            for case in cases:
                try:
                    response = client.hit_test(settings.dataset_id, case["question"], **config)
                    records = response.get("records") or []
                    docs = [str(((record.get("segment") or {}).get("document") or {}).get("name") or "") for record in records]
                    content = "\n".join(str((record.get("segment") or {}).get("content") or "") for record in records)
                    scores = [float(record["score"]) for record in records if record.get("score") is not None]
                    case_rows.append(
                        {
                            "ok": True,
                            "document_hit": document_hit(docs, case.get("expected_documents") or []),
                            "term_coverage": term_coverage(content, case.get("expected_terms") or []),
                            "best_score": max(scores) if scores else 0,
                            "latency_ms": float(response.get("latency_ms") or 0),
                        }
                    )
                except Exception as exc:
                    case_rows.append({"ok": False, "error": str(exc)})
            ok_rows = [row for row in case_rows if row.get("ok")]
            results.append(
                {
                    **config,
                    "success_rate": round(len(ok_rows) / len(case_rows), 4) if case_rows else 0,
                    "document_hit_rate": round(statistics.fmean(float(row["document_hit"]) for row in ok_rows), 4) if ok_rows else 0,
                    "term_coverage": round(statistics.fmean(row["term_coverage"] for row in ok_rows), 4) if ok_rows else 0,
                    "average_best_score": round(statistics.fmean(row["best_score"] for row in ok_rows), 4) if ok_rows else 0,
                    "average_latency_ms": round(statistics.fmean(row["latency_ms"] for row in ok_rows), 2) if ok_rows else 0,
                }
            )
            print(config, results[-1])
    ranked = sorted(results, key=lambda row: (row["document_hit_rate"], row["term_coverage"], -row["average_latency_ms"]), reverse=True)
    report = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "case_count": len(cases),
        "best_configuration": ranked[0] if ranked else None,
        "results": results,
    }
    save_experiment(report)
    return report


def save_experiment(report: dict[str, Any]) -> None:
    report_dir = ROOT / "reports"
    report_dir.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    json_path = report_dir / f"retrieval_ab_{stamp}.json"
    md_path = report_dir / f"retrieval_ab_{stamp}.md"
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    lines = [
        "# 检索策略 A/B 实验",
        "",
        f"测试用例：{report['case_count']} 个",
        "",
        "| 检索方式 | top_k | 文档命中率 | 关键词覆盖率 | 平均最高分 | 平均延迟(ms) |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for row in report["results"]:
        lines.append(
            f"| {row['search_method']} | {row['top_k']} | {row['document_hit_rate']:.2%} | "
            f"{row['term_coverage']:.2%} | {row['average_best_score']:.4f} | {row['average_latency_ms']:.2f} |"
        )
    lines.extend(["", "## 推荐配置", "", f"`{json.dumps(report['best_configuration'], ensure_ascii=False)}`"])
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="Compare Dify retrieval configurations")
    parser.add_argument("--limit", type=int)
    args = parser.parse_args()
    report = run_experiments(args.limit)
    print(json.dumps(report["best_configuration"], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

