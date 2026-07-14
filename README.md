# 只狼领域知识库 RAG 智能问答系统

基于 **Python、FastAPI、Dify、Docker、Ollama、Qwen3、GPT 与 Weaviate** 构建的垂直领域 RAG 应用。项目覆盖数据采集、知识清洗、向量检索、模型路由、流式问答、来源追溯、自动评测与增量同步，面向 AI 应用开发岗位的课程与个人作品集展示。

![只狼 RAG 智能问答系统界面](docs/images/sekiro-ui.png)

## 项目亮点

- 从小黑盒《只狼：影逝二度》百科整理 530 个词条，生成 30 个 Markdown 知识文档和 3426 个向量片段。
- 使用 Dify 与 Weaviate 完成 Embedding、语义检索和检索增强生成。
- 使用 FastAPI 封装统一服务，支持阻塞调用、SSE 流式输出、多轮会话和健康检查。
- GPT 主模型限流或异常时，自动降级到本地 Ollama + Qwen3。
- 返回命中文档、片段分数、原始来源链接和词条 ID，降低黑盒回答风险。
- 通过 grounding guardrail 修正无依据精确数值和已知错误战斗机制。
- 建立领域评测集，完成语义、全文、混合检索及不同 `top_k` 的 9 组 A/B 实验。
- 使用 SHA-256 内容哈希检测知识变化，只同步新增或修改的文档。
- 提供用户反馈、运行指标、数据质量报告、23 项自动化测试和一键启动脚本。

## 系统架构

```mermaid
flowchart LR
    A[小黑盒百科 API] --> B[Python 采集与清洗]
    B --> C[Markdown 知识文档]
    C --> D[Dify / Weaviate 向量知识库]
    U[用户] --> E[FastAPI 统一服务]
    E --> F[GPT 主应用]
    E --> G[Qwen 本地备用应用]
    F --> D
    G --> D
    E --> H[来源引用与反馈日志]
    I[自动评测与 A/B 实验] --> D
    J[SHA-256 增量同步] --> D
```

> 本项目使用的是 RAG，而不是重新训练 GPT 或 Qwen 的模型参数。Embedding 模型负责语义检索，聊天模型负责结合检索片段生成回答。

## 本地评测结果

| 指标 | 结果 |
| --- | --- |
| 百科词条 | 530 |
| 知识文档 | 30 |
| 向量片段 | 3426 |
| 领域检索问题 | 22 |
| 检索 A/B 配置 | 9 组 |
| 文档命中率 | 100% |
| 最佳关键词覆盖率 | 68.18% |
| 自动化测试 | 23 项 |

以上结果来自本地评测集，不代表通用公开基准。

## 快速开始

### 1. 环境要求

- Windows 10/11
- Python 3.11+
- Docker Desktop 与本地 Dify
- Ollama
- `qwen3:4b` 与 `qwen3-embedding:0.6b`

### 2. 安装依赖

```powershell
git clone https://github.com/renty551-tech/sekiro-rag-assistant.git
cd sekiro-rag-assistant
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
```

在 `.env` 中填写本地 Dify 地址、应用 ID、数据集 ID 和 API Key。真实密钥不要提交到 Git。

### 3. 拉取本地模型

```powershell
ollama pull qwen3:4b
ollama pull qwen3-embedding:0.6b
```

### 4. 构建知识文档

```powershell
.\.venv\Scripts\python.exe build_sekiro_kb.py
```

脚本会读取小黑盒百科目录 API，抓取词条正文并在本地生成 `sekiro_kb/`。运行前请确认数据来源允许相应用途。

### 5. 配置 Dify

```powershell
.\.venv\Scripts\python.exe setup_sekiro_dify.py
.\.venv\Scripts\python.exe provision_ai_features.py
```

### 6. 启动项目

```powershell
.\.venv\Scripts\python.exe start_sekiro_project.py
```

也可以双击 `启动只狼AI.cmd`。自定义安装路径时，在 `.env` 中设置 `DIFY_COMPOSE_FILE`、`DOCKER_CLI_PATH` 和 `OLLAMA_CLI_PATH`。

## 服务地址

- 可视化问答页面：`http://127.0.0.1:8088/docs`
- FastAPI 服务：`http://127.0.0.1:8088`
- OpenAPI 定义：`http://127.0.0.1:8088/openapi.json`
- Dify 控制台：`http://localhost`

## API

| 方法 | 路径 | 功能 |
| --- | --- | --- |
| `GET` | `/health` | 检查 Dify、Ollama、API Key 和模型状态 |
| `POST` | `/api/chat` | 阻塞式问答与模型路由 |
| `POST` | `/api/chat/stream` | SSE 流式问答 |
| `POST` | `/api/feedback` | 保存点赞与点踩反馈 |
| `GET` | `/api/stats` | 查看知识规模和评测摘要 |

请求示例：

```json
{
  "question": "苇名弦一郎第三阶段怎么打？",
  "mode": "auto",
  "conversation_id": null
}
```

## 自动评测与实验

```powershell
# 只测试知识检索
.\.venv\Scripts\python.exe evaluate_sekiro_rag.py --retrieval-only

# 测试本地 Qwen 完整问答
.\.venv\Scripts\python.exe evaluate_sekiro_rag.py --mode local

# 运行检索 A/B 实验
.\.venv\Scripts\python.exe optimize_retrieval.py

# 运行自动化测试
.\.venv\Scripts\python.exe -m unittest discover -s tests -q
```

## 增量同步

```powershell
# 检测本地知识变化
.\.venv\Scripts\python.exe sync_sekiro_knowledge.py

# 上传新增或修改的文档
.\.venv\Scripts\python.exe sync_sekiro_knowledge.py --push
```

为避免误删，脚本只报告本地已删除文件，不会自动删除 Dify 中的文档。

## 项目结构

```text
sekiro_ai/                 FastAPI 服务、Dify 客户端、评测与同步模块
sekiro_ai/static/          只狼主题前端页面
tests/                     自动化测试
design-system/             UI 设计规范
build_sekiro_kb.py         百科采集、清洗与 Markdown 生成
setup_sekiro_dify.py       Dify 数据集和应用初始化
start_sekiro_project.py    Dify、Ollama 与 API 一键启动
eval_cases.json            领域评测集
```

## 数据与安全说明

- `.env`、API Key、Dify 密码、反馈日志和本机状态文件均通过 `.gitignore` 排除。
- 本仓库不提交第三方站点的原始 HTML 和完整知识文档，只提供数据处理代码。
- 小黑盒和《只狼：影逝二度》相关名称与内容归各自权利方所有。
- 界面图片仅用于非商业课程与作品集演示，商业使用前应替换为拥有明确授权的素材。
