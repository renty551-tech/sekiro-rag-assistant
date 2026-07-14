# -*- coding: utf-8 -*-
from __future__ import annotations

import json
import time

from sekiro_ai.config import Settings
from setup_sekiro_dify import DifyClient


APP_ID = Settings.from_env().primary_app_id

QUESTIONS = [
    "给我一份新手开荒攻略，不要只讲基础操作，也说技能和义手优先级",
    "前期技能怎么点？我刚打到苇名城",
    "赤鬼怎么打？总是被抓死",
    "源之琉璃怎么获得？",
    "龙之还乡结局怎么达成？",
    "MOD怎么安装，和原版有什么区别？",
]


def ask(client: DifyClient, question: str) -> dict:
    payload = {
        "inputs": {},
        "query": question,
        "response_mode": "blocking",
        "conversation_id": None,
        "parent_message_id": None,
        "files": [],
    }
    return client.request_json("POST", f"/console/api/apps/{APP_ID}/chat-messages", payload)


def main() -> None:
    client = DifyClient()
    client.login()

    results: list[dict] = []
    for question in QUESTIONS:
        item = {"question": question, "ok": False, "answer": "", "error": ""}
        for attempt in range(1, 4):
            try:
                response = ask(client, question)
                item["ok"] = True
                item["answer"] = response.get("answer") or ""
                item["metadata"] = response.get("metadata") or {}
                break
            except Exception as exc:
                item["error"] = f"attempt {attempt}: {exc}"
                time.sleep(2 * attempt)
        results.append(item)

    for item in results:
        print("\n===== QUESTION =====")
        print(item["question"])
        print("----- STATUS -----")
        print("OK" if item["ok"] else "ERROR")
        if item["ok"]:
            print("----- ANSWER -----")
            print(item["answer"][:1800])
        else:
            print(item["error"])

    summary = {
        "passed": sum(1 for item in results if item["ok"]),
        "total": len(results),
        "errors": [
            {"question": item["question"], "error": item["error"]}
            for item in results
            if not item["ok"]
        ],
    }
    print("\n===== SUMMARY =====")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
