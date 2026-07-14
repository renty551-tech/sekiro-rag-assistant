from __future__ import annotations

import json
import re
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from sekiro_ai.api import STATIC_DIR, app
from sekiro_ai.clients import DifyAPIError, apply_grounding_guardrail, extract_sources
from sekiro_ai.evaluator import document_hit, percentile, summarize, term_coverage
from sekiro_ai.sync import detect_changes


class EvaluationTests(unittest.TestCase):
    def test_term_coverage(self) -> None:
        self.assertEqual(term_coverage("建议使用弹反和雷反", ["弹反", "雷反", "鸣种"]), 0.6667)

    def test_document_hit(self) -> None:
        self.assertTrue(document_hit(["01_BOSS.md"], ["01_BOSS.md", "24_精英敌人.md"]))
        self.assertFalse(document_hit(["11_忍义手.md"], ["01_BOSS.md"]))

    def test_percentile(self) -> None:
        self.assertEqual(percentile([10, 20, 30, 40], 0.95), 40)

    def test_summary_without_refusal_cases(self) -> None:
        summary = summarize(
            [
                {
                    "retrieval_ok": True,
                    "retrieval_document_hit": True,
                    "retrieval_term_coverage": 1,
                    "retrieval_latency_ms": 10,
                    "chat_attempted": True,
                    "chat_ok": True,
                    "should_refuse": False,
                    "answer_term_coverage": 1,
                    "source_count": 1,
                    "chat_latency_ms": 100,
                }
            ]
        )
        self.assertIsNone(summary["refusal_accuracy"])
        self.assertEqual(summary["chat_success_rate"], 1)


class SourceTests(unittest.TestCase):
    def test_extract_sources(self) -> None:
        response = {
            "metadata": {
                "retriever_resources": [
                    {
                        "document_name": "01_BOSS.md",
                        "segment_id": "seg-1",
                        "score": 0.88,
                        "content": "来源链接：https://api.xiaoheihe.cn/wiki/get_article_for_app/?article_id=159303&wiki_id=814380 词条 ID：159303",
                    }
                ]
            }
        }
        sources = extract_sources(response)
        self.assertEqual(sources[0]["article_id"], "159303")
        self.assertIn("article_id=159303", sources[0]["source_url"])

    def test_catalog_match_prefers_document_category(self) -> None:
        response = {
            "metadata": {
                "retriever_resources": [
                    {
                        "document_name": "01_BOSS.md",
                        "segment_id": "seg-2",
                        "content": "苇名弦一郎打法：以弹反为主。\nBoss\n苇名七本枪 山内式部利胜",
                    }
                ]
            }
        }
        source = extract_sources(response)[0]
        self.assertEqual(source["article_id"], "159303")

    def test_grounding_guardrail_removes_unsupported_percentage(self) -> None:
        answer, warnings = apply_grounding_guardrail(
            "血量低于60%时容易失败。", {"metadata": {"retriever_resources": [{"content": "保持较高血量。"}]}}
        )
        self.assertEqual(answer, "血量较低时容易失败。")
        self.assertEqual(warnings[0]["claim"], "60%")

    def test_grounding_guardrail_keeps_supported_percentage(self) -> None:
        answer, warnings = apply_grounding_guardrail(
            "低于50%会变化。", {"metadata": {"retriever_resources": [{"content": "低于50%会变化。"}]}}
        )
        self.assertEqual(answer, "低于50%会变化。")
        self.assertEqual(warnings, [])

    def test_grounding_guardrail_corrects_domain_phrase(self) -> None:
        answer, warnings = apply_grounding_guardrail(
            "被雷击中后立即起跳，雷反是唯一有效应对方式。保持距离：避免贴身。",
            {"metadata": {"retriever_resources": []}},
        )
        self.assertIn("看到雷击动作后先起跳", answer)
        self.assertIn("高收益的主要应对方式", answer)
        self.assertIn("保持近身压制", answer)
        self.assertEqual(len(warnings), 3)

    def test_grounding_guardrail_rewrites_percentage_before_health(self) -> None:
        answer, _ = apply_grounding_guardrail(
            "建议维持80%以上血量。", {"metadata": {"retriever_resources": []}}
        )
        self.assertEqual(answer, "建议保持较高血量。")

    def test_grounding_guardrail_disambiguates_genichiro_phase(self) -> None:
        answer, warnings = apply_grounding_guardrail(
            "苇名弦一郎第三阶段（结局战）需要雷反。", {"metadata": {"retriever_resources": []}}
        )
        self.assertEqual(answer, "苇名弦一郎第三阶段（天守阁巴之雷阶段）需要雷反。")
        self.assertEqual(warnings[0]["type"], "entity_disambiguation")


class SyncTests(unittest.TestCase):
    def test_detect_changes(self) -> None:
        changes = detect_changes({"a.md": "1", "b.md": "2"}, {"a.md": "1", "b.md": "3", "c.md": "4"})
        self.assertEqual(changes, {"new": ["c.md"], "changed": ["b.md"], "removed": []})


class ApiTests(unittest.TestCase):
    def test_ui_does_not_attach_answer_art_until_finalize(self) -> None:
        script = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
        create_block = script.split("function createAssistantMessage", 1)[1].split(
            "function displayDocumentName", 1
        )[0]
        finalize_block = script.split("function finalizeAssistant", 1)[1].split(
            "function showError", 1
        )[0]

        self.assertNotIn("applyAnswerArt(article, question)", create_block)
        self.assertIn("revealAnswerArt(article, question)", finalize_block)

    def test_ui_keeps_clean_pending_parchment_until_art_is_ready(self) -> None:
        script = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
        styles = (STATIC_DIR / "style.css").read_text(encoding="utf-8")
        reveal_block = script.split("async function revealAnswerArt", 1)[1].split(
            "function clearAnswerArt", 1
        )[0]
        finalize_block = script.split("function finalizeAssistant", 1)[1].split(
            "function showError", 1
        )[0]

        self.assertNotIn("article.classList.remove('art-pending');", finalize_block)
        self.assertIn("article.classList.remove('art-pending');", reveal_block)
        self.assertIn(".assistant-message.art-pending .message-content::before", styles)
        self.assertIn("background-size: 155% 135%;", styles)

    def test_ui_answer_art_is_visible_enough(self) -> None:
        script = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
        art_block = script.split("const answerArtOptions = [", 1)[1].split("];", 1)[0]
        opacities = [float(value) for value in re.findall(r"opacity:\s*(0?\.\d+)", art_block)]

        self.assertEqual(len(opacities), 8)
        self.assertGreaterEqual(min(opacities), 0.45)

    def test_streaming_caret_does_not_reuse_answer_art_pseudo_element(self) -> None:
        script = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
        styles = (STATIC_DIR / "style.css").read_text(encoding="utf-8")

        self.assertNotIn(".streaming-content::after", styles)
        self.assertIn(".stream-caret", styles)
        self.assertIn("renderStreamingMarkdown(streamedAnswer)", script)

    def test_ui_html_disables_browser_cache(self) -> None:
        response = TestClient(app).get("/docs")

        self.assertEqual(response.status_code, 200)
        self.assertIn("no-store", response.headers.get("cache-control", ""))

    def test_blocking_chat_falls_back_when_answer_only_contains_think_tag(self) -> None:
        think_only = {"answer": "</think>", "metadata": {"retriever_resources": []}}
        successful = {
            "answer": "按下垫步键迎向突刺即可识破。",
            "conversation_id": "conv-clean",
            "message_id": "msg-clean",
            "metadata": {"retriever_resources": []},
        }
        with patch("sekiro_ai.api._chat_once", side_effect=[think_only, successful]):
            response = TestClient(app).post(
                "/api/chat", json={"question": "识破怎么用？", "mode": "auto"}
            )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["fallback_used"])
        self.assertEqual(response.json()["answer"], successful["answer"])

    def test_stream_rejects_answer_only_containing_think_tag(self) -> None:
        events = iter(
            [
                {
                    "event": "message",
                    "answer": "</think>",
                    "conversation_id": "conv-think",
                    "message_id": "msg-think",
                },
                {
                    "event": "message_end",
                    "conversation_id": "conv-think",
                    "message_id": "msg-think",
                    "metadata": {"retriever_resources": []},
                },
            ]
        )
        with patch("sekiro_ai.api._client") as client_factory:
            client_factory.return_value.stream_chat.return_value = events
            response = TestClient(app).post(
                "/api/chat/stream", json={"question": "识破怎么用？", "mode": "local"}
            )

        payloads = [
            json.loads(line.removeprefix("data: "))
            for line in response.text.splitlines()
            if line.startswith("data: ")
        ]
        self.assertNotIn("complete", [item["event"] for item in payloads])
        self.assertEqual(payloads[-1]["event"], "error")

    def test_stream_emits_complete_event_with_sources(self) -> None:
        events = iter(
            [
                {
                    "event": "message",
                    "answer": "建议使用弹反。",
                    "conversation_id": "conv-stream",
                    "message_id": "msg-stream",
                },
                {
                    "event": "message_end",
                    "conversation_id": "conv-stream",
                    "message_id": "msg-stream",
                    "metadata": {
                        "usage": {"total_tokens": 42},
                        "retriever_resources": [
                            {
                                "document_name": "01_BOSS.md",
                                "segment_id": "segment-1",
                                "score": 0.9,
                                "content": (
                                    "苇名弦一郎攻略\n"
                                    "来源链接：https://api.xiaoheihe.cn/wiki/get_article_for_app/"
                                    "?article_id=172092&wiki_id=814380\n"
                                    "词条 ID：172092"
                                ),
                            }
                        ],
                    },
                },
            ]
        )
        with patch("sekiro_ai.api._client") as client_factory:
            client_factory.return_value.stream_chat.return_value = events
            response = TestClient(app).post(
                "/api/chat/stream", json={"question": "弦一郎怎么打？", "mode": "local"}
            )

        self.assertEqual(response.status_code, 200)
        payloads = [
            json.loads(line.removeprefix("data: "))
            for line in response.text.splitlines()
            if line.startswith("data: ")
        ]
        complete = next(item for item in payloads if item["event"] == "complete")
        self.assertEqual(complete["answer"], "建议使用弹反。")
        self.assertEqual(complete["conversation_id"], "conv-stream")
        self.assertEqual(complete["sources"][0]["article_id"], "172092")

    def test_auto_mode_falls_back_to_local(self) -> None:
        successful = {
            "answer": "使用弹反并在第三阶段进行雷反。",
            "conversation_id": "conv-1",
            "message_id": "msg-1",
            "metadata": {"retriever_resources": []},
        }
        with patch(
            "sekiro_ai.api._chat_once",
            side_effect=[DifyAPIError("model cooldown", 429), successful],
        ):
            response = TestClient(app).post(
                "/api/chat", json={"question": "弦一郎怎么打？", "mode": "auto"}
            )
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertTrue(body["fallback_used"])
        self.assertEqual(body["model_route"], "local")

    def test_auto_mode_falls_back_on_empty_answer(self) -> None:
        empty = {"answer": "", "metadata": {"retriever_resources": []}}
        successful = {
            "answer": "使用弹反。",
            "conversation_id": "conv-2",
            "message_id": "msg-2",
            "metadata": {"retriever_resources": []},
        }
        with patch("sekiro_ai.api._chat_once", side_effect=[empty, successful]):
            response = TestClient(app).post(
                "/api/chat", json={"question": "怎么打？", "mode": "auto"}
            )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["fallback_used"])


if __name__ == "__main__":
    unittest.main()
