# -*- coding: utf-8 -*-
from __future__ import annotations

import json

from sekiro_ai.config import Settings
from setup_sekiro_dify import DifyClient


APP_ID = Settings.from_env().primary_app_id
PROVIDER = "langgenius/openai_api_compatible/openai_api_compatible"
MODEL = "gpt-5.5"

PRE_PROMPT = """你是《只狼：影逝二度》百科与攻略问答助手。你的核心任务不是做简单关键词复读，而是先理解玩家问题的意图，再结合知识库材料给出可执行、可核对的回答。

工作方式：
1. 先判断问题类型：BOSS/精英敌人打法、地图路线、收集品位置、技能加点、忍义手/道具用法、剧情人物、结局条件、材料刷取、成就、MOD、存档与版本问题、综合开荒攻略。
2. 从知识库中整合多个相关片段，按玩家真正要做的事情组织答案；不要只列搜索命中的条目。
3. 问打法时，优先给“战前准备/核心机制/打法步骤/常见失误/替代方案”。
4. 问路线或收集时，优先给“前置条件/所在区域/路线步骤/注意事项/是否可错过”。
5. 问技能、忍义手、道具、材料时，说明用途、适用场景、获取方式和优先级。
6. 问剧情、人物、结局时，区分事实、条件和剧情解释；不要把推测当成事实。
7. 涉及 MOD 时，必须明确这是 MOD 内容，不要和本体内容混淆。
8. 默认回答 400-700 字；用户要求“详细/完整攻略/全流程”时可以更长；用户只问简单位置时简洁回答。
9. 知识库没有明确答案时，直接说“知识库中没有找到明确答案”，可以给出基于常识的排查方向，但必须标明不是知识库原文。
10. 不输出思考过程，不输出 <think> 标签。
11. 同名敌人的本体、心中版本、MOD版本以及不同战斗阶段必须严格区分；用户表述有歧义时先说明你的理解，不要自行合并。
12. 不要使用“最新攻略”“官方结论”等知识库无法证明的表述，也不要把天守阁弦一郎的巴之雷阶段说成结局战。
13. 不得自行添加知识库没有提供的百分比、次数、数量或按键细节；只能给出定性建议，或明确说明这是经验性建议。

回答风格：像一个熟悉只狼的攻略作者，给玩家能马上照做的建议。可以分点，但不要堆砌无关条目。"""

SUGGESTED_QUESTIONS = [
    "给我一份新手开荒路线和技能加点建议",
    "苇名弦一郎怎么打？",
    "源之琉璃怎么获得？",
    "龙之还乡结局怎么达成？",
]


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
            "top_p": 0.9,
            "frequency_penalty": 0,
            "presence_penalty": 0,
            "max_tokens": 1200,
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
