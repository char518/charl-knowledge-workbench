<a id="zh"></a>

# charl 的知识工作台 · 企业知识库 RAG Agent 工作台（V3）

**简体中文** | [English](#english)

一套前后端分离的企业知识库工作台：全量后端收敛至 **Python + FastAPI + LangGraph + Milvus**，支持 **RBAC 权限与独立员工问答门户**，并接入 **语雀 / 飞书（Wiki + Docx）/ 腾讯文档** 在线文档连接器。

**解决什么问题**：企业的制度、流程、产品文档散落在多个系统，员工查找费时、回答缺少依据。本项目把「文档解析 / OCR → 结构化切分 → 混合检索（Milvus 向量 + BM25）→ 证据门控 → 带引用的问答 / 深度研究报告」做成一条可观测的完整链路，并内置知识库检索配置、问答日志、赞踩纠正回流与召回测试集，让知识库可配置、可追溯、可持续优化。

**核心能力**：多格式文档与在线文档接入 · 7 种切分策略 · per-KB 检索配置 · 带引用的多轮问答与深度研究（Agentic RAG）· RBAC 与 L1–L4 密级保护 · 开放 API（Bearer）· 管理后台（看板 / 日志 / 模型配置 / 召回测试）· 本地 / OpenAI 兼容 LLM、Embedding、Reranker 可切换 · Docker Compose 一键部署。

**技术栈**：FastAPI + LangGraph + SQLite / PostgreSQL + Milvus + SQLite FTS5 + Vue 3 + Vite + Docker。

> 深入阅读：[工程评审与新人上手指南](docs/engineering-review-and-onboarding.md)、[产品体验与功能差距分析（对标 RAGFlow/FastGPT/MaxKB）](docs/product-gap-analysis.md)（链路原理 / 数据模型 / API 一览 / 评审与优化清单 / 七天学习路径 / 故障排查 FAQ）。
>
> 作者：[charl518](https://github.com/char518) · 仓库：[char518/charl-knowledge-workbench](https://github.com/char518/charl-knowledge-workbench) · 许可：[MIT](LICENSE)

![登录页](docs/screenshots/login.png)

## 1. 核心能力

- **Quiet Indigo 设计系统**：靛蓝主色 + 发丝边框 + 分层微阴影 + 胶囊徽章 + 统一微交互（hover 抬升/press/焦点环/skeleton 扫光）；**⌘K 命令面板**全局快速导航与快捷操作
- **双门户分离**
  - `/chat`：员工问答门户（无管理侧栏、知识库切换、参考来源、原文预览/跳转、赞踩反馈、会话重命名/删除）
  - `/admin/*`：管理后台（总览、知识库、数据源、上传、文档、Chunk、检索调试、问答日志、成员管理、模型配置）
- **极简 RBAC**
  - `admin` / `member` 双角色、PBKDF2 密码、HMAC Token + HttpOnly Cookie
  - 知识库可见性（public / restricted）+ 成员授权
  - 会话严格个人隔离（管理员也只能访问本人会话）
  - 数据密级 L1–L4，L3/L4 或禁止外发知识库自动阻断向公网 LLM 发送原文
- **生产交付能力**
  - 生产就绪体检 `/api/admin/readiness` + 总览看板体检卡（fail/warn/ok + 修复指引）
  - 上传流式落盘 + 同内容去重、文档重命名/跨库移动、legacy `.xls`/`.doc` 解析回退
  - 文档/会话服务端分页与搜索；限流计数 SQLite 共享 + 调度器 leader 选举（单节点多 worker 安全）
  - 只读压测脚本 `scripts/loadtest.py` 与部署容量指南（文档 §14）
  - 问答日志 CSV 导出、保留期自动清理、备份/恢复脚本、Prometheus `/api/metrics`
- **文档接入**
  - 本地上传（multipart 异步任务 + SSE 进度）：PDF、DOCX、XLSX、PPTX、Markdown、TXT、CSV、HTML、图片
  - 在线文档：语雀 OpenAPI、飞书 Wiki + Docx Blocks + Sheets/Bitable、腾讯文档 OAuth2 / URL 导入
  - 增量同步：`SHA-256 + version/updated_at` 比对，无变化零重算；定时同步 `interval:秒` 或 5 段 cron
- **模型配置中心**
  - `/admin/model-config`：集中配置 LLM / Embedding / Reranker，支持启用模式、Base URL、模型、API Key、温度、超时、上下文预算、密级保护和连接测试
  - 保存后立即生效，无需重启；配置使用 Fernet 加密持久化到 `app_meta.model_config_enc`，接口只返回密钥掩码
  - 修改 Embedding 配置会自动在后台重新向量化全部 Chunk 并重建 Milvus 索引，页面实时展示重建进度
  - 员工问答页顶部实时显示 `LLM 模式` / `本地检索模式` 状态标签
- **RAG 核心**
  - 分层模型：Document → Section → Chunk → Vector
  - **7 种切分策略**：自动 / 章节结构 / 语义聚合 / 固定窗口 / 表格优先 / **QA 问答对**（问/答标记或问题/答案表格提取，原子保护，按问题向量化，对标 FastGPT）/ **父子分段**（~1200 字父块存上下文、~320 字子块检索、命中返回父块，对标 Dify）
  - **per-KB 检索配置**：每个知识库可配 检索模式 / TopK / 相似度阈值 / RRF-K / 重排开关（知识库编辑页），单库问答与深度研究自动生效，请求显式参数优先；检索调试页支持「跟随知识库配置」验证
  - **调优闭环**：`/admin/recall-tests` 召回测试集（期望文档/关键词 → 命中率报表 + 历史回放，跟随 KB 检索配置）；员工 👎 → 管理员纠正回答 → 一键沉淀为 QA 知识回流知识库
  - **标签/元数据过滤**：文档标签（≤20）与元数据，检索 AND 过滤下推，聊天/研究/检索调试均支持 tags 参数
  - **问答体验**：来源命中词高亮、回答后 3 条可点击追问建议、KB 级兜底话术、QA 直接回复（高置信问答对绕过 LLM 直返标准答案）
  - **运营可见**：日志页「登录审计」（登录/锁定/改密留痕）与「用量统计」（按日/按用户问题量、拒答率、tokens、成本估算）
  - **切分可视化干预**：Chunk 页「边界视图」按原文顺序展示切分状态，支持句末拆分 / 相邻合并 / 双向移动边界，索引即时重建；QA/父块/表格保护性禁拆合
  - **开放 API**：`/admin/api-keys` 管理 API Key（哈希存储、一次性明文、scope/KB 授权、限流、过期、轮换）；`/api/v1/retrieval|chat|kbs|documents` 供 OA/工单等业务系统 Bearer 调用，OpenAPI 文档 `/docs`
  - 混合检索：Milvus COSINE 向量 + SQLite **FTS5（jieba 分词）BM25** + RRF 融合；查询词自动过滤单字虚词与短数字，扩大候选后用加权关键词覆盖度筛选证据并剔除只命中泛词的噪声片段
  - 可选 Reranker：`none | openai_compatible | jina`
  - LangGraph Agent：`understand → retrieve → prefetch → compose`，证据不足直接拒答
  - **DeepResearch / Agentic RAG**：聊天页「深度研究」开关，`Plan 拆解子问题 → 多轮混合检索 → Reflect 评估补检 → 报告级回答`，带轮数/查询数/时间预算护栏与密级外发保护；研究过程（子问题覆盖/轮次/缺口）实时可视化并落库可回放；未配置 LLM 时降级多路检索 + 本地抽取报告（`/api/research` SSE，详见工程评审文档 §15）
  - 真实 LLM：OpenAI 兼容 `/chat/completions` 流式输出（OpenAI / DeepSeek / 通义 / vLLM / Ollama），无 Key 时回退本地抽取式回答；Prompt 区分「本轮参考资料未提及」与「知识库没有」，历史消息只用于理解指代，输出会校验/清理越界引用
  - 来源溯源：Chunk ID、文档、知识库、页码、章节、原文链接、向量/BM25/融合分；参考来源标注已引用/未引用，问答日志记录含生成的总耗时与证据覆盖度置信度

## 2. 架构

```text
Frontend (Vue 3 + Vue Router)
  /login          Login.vue
  /chat/:id?      PortalLayout + EmployeeChat（员工问答门户）
  /admin/*        AdminLayout + AppSidebar（管理后台）
        │  JSON / SSE（Bearer + HttpOnly Cookie）
        ▼
FastAPI Backend (backend/app)
  auth / users / kbs / sources / jobs / documents / chunks / retrieval / chat
  ├── LangGraph Agent（query rewrite → hybrid+FTS5 → prefetch → LLM / local）
  ├── Ingest Pipeline（PyMuPDF / python-docx / openpyxl / python-pptx / Vision OCR / RapidOCR）
  ├── Jobs（ingest_jobs + ThreadPool + SSE + 定时同步）
  └── Connectors（yuque / feishu / tencent_docs + sync_engine + Fernet 加密凭证）
        │
        ├── SQLite（主数据 + FTS5 + 任务/用户/权限/日志）
        ├── Milvus（Milvus Lite 或远程集群，kb_id 标量过滤）
        └── LLM / Embedding（OpenAI 兼容接口，无 Key 自动降级）
```

## 3. 快速开始

要求：Node.js 22+、Python 3.12（或 3.11），macOS 可获得完整 Vision OCR；Linux/Docker 可使用 Tesseract/ RapidOCR。

```bash
npm run setup     # 创建 backend/.venv、安装 Python/前端依赖（含 dev 依赖）
npm run dev       # 开发模式：FastAPI (8787) + Vite (5173，/api 代理)
# 或单容器模式（推荐演示/交付）：
npm run build && npm run start:backend   # 仅 8787 一个端口，UI+API 同源托管
npm run seed      # 可选：注入演示文档与示例会话（默认 SEED=0 不自动注入）
```

访问 http://localhost:5173：

1. 未登录会跳转 `/login`。
2. 首次启动且未配置 `ADMIN_PASSWORD` 时，会在后端启动日志中打印一次随机管理员密码；
   也可以在 `backend/.env` 中设置 `ADMIN_USERNAME` / `ADMIN_PASSWORD` 固定初始账号。
3. 设置 `SEED_DEMO_USERS=1` 会额外初始化演示普通员工 `staff / StaffDemo123!`。
4. 普通员工登录后进入 `/chat`；管理员登录后进入后台，也可通过顶部「管理后台 ↗」切换。

### 前端与后端分开部署

```bash
npm run build                                       # frontend/dist
VITE_API_BASE=https://api.example.com npm run build # 指向独立后端
npm run start:backend                               # uvicorn 0.0.0.0:8787
```

### Docker Compose（App + 独立 Milvus）

```bash
ADMIN_PASSWORD='请设置强密码' docker compose up -d --build
# 访问 http://localhost:8080
```

包含：多阶段构建的 Nginx 前端 + FastAPI 后端，以及独立 Milvus standalone 服务。

## 4. 配置真实 LLM / Embedding / Milvus

复制 `backend/.env.example` 为 `backend/.env`：

```bash
# LLM（OpenAI 兼容）
LLM_ENABLED=auto
LLM_API_KEY=sk-...
LLM_BASE_URL=https://api.openai.com/v1
LLM_MODEL=gpt-4o-mini

# Embedding
EMBEDDING_PROVIDER=auto
EMBEDDING_API_KEY=sk-...
EMBEDDING_MODEL=text-embedding-3-small

# 向量库：auto = 优先 Milvus，失败回退 SQLite
VECTOR_BACKEND=auto
MILVUS_URI=./data/milvus.db          # 本地 Milvus Lite
# MILVUS_URI=http://127.0.0.1:19530  # 远程 Milvus

# 权限与密级
ADMIN_USERNAME=admin
ADMIN_PASSWORD=
SEED_DEMO_USERS=0
LLM_ALLOW_SENSITIVE_EXTERNAL=0
CORS_ORIGINS=http://localhost:5173

# 可选 Reranker
RERANKER_PROVIDER=none               # none | openai_compatible | jina
RERANKER_MODEL=BAAI/bge-reranker-v2-m3
```

- 默认 `SEED=0` 不注入演示数据；需要演示时执行 `npm run seed`（或 `SEED=1`）。
- 未配置 LLM：自动回退本地抽取式回答，功能完整可离线演示。
- 切换 Embedding 模型：启动时自动检测签名并重算全部 Chunk 向量，同时重建 Milvus 索引。
- 远程 Embedding 探活失败不会阻塞启动，向量服务标记为降级并在检索时自动跳过向量召回。

### 4.1 管理后台模型配置（推荐）

管理员登录后进入 `/admin/model-config`，可以不改 `.env`、不重启服务地在线调整三类模型：

| 分组 | 可配置项 | 说明 |
| --- | --- | --- |
| LLM | 启用模式 `auto / on / off`、Base URL、模型、API Key、温度、超时、上下文预算、密级外发开关 | 兼容 OpenAI / DeepSeek / 通义 / Ollama / vLLM 等 OpenAI 兼容接口 |
| Embedding | 服务商 `auto / openai / hash`、Base URL、模型、API Key | 保存后后台重算全部 Chunk 向量并重建向量索引 |
| Reranker | 服务商 `none / openai_compatible / jina`、Base URL、模型、API Key、top N | 可选，用于混合检索后的二次精排 |

- 每组都提供「测试连接」（使用当前表单内容探活，不落库）和独立的「保存 XX 配置」按钮；页面顶部另有「保存全部配置」。
- 修改后页面会提示「未保存」并阻止误离开页面（离开前会确认）；测试通过后也会提示尚未保存。
- LLM 启用模式为 `auto` 但未填写 API Key 时，页面会明确提示不会启用并建议选择「强制启用」；若测试连接通过但无密钥，会自动切换为「强制启用」提醒保存。
- API Key 使用 Fernet 加密存储在 `app_meta.model_config_enc`，接口只返回 `****后四位` 掩码；输入框留空表示保持原密钥不变，勾选「清除」才会删除。
- 管理后台保存的配置在服务重启后自动加载，且优先于 `.env` 中的同名配置；如需回到纯环境变量管理，可清空页面中的密钥后按需重新配置，或删除数据库 `app_meta` 表中的 `model_config_enc` 记录。
- 未配置 LLM 或启用模式为 `off` 时，员工端顶部会显示「本地检索模式」，提示当前回答由本地抽取生成；启用后显示「LLM 模式」及模型名。

## 5. 在线文档连接器

在 `/admin/sources` 配置数据源，选择目标知识库后即可手动同步或配置定时同步。

| 平台 | 凭证 | 说明 |
| --- | --- | --- |
| 语雀 | Token / 自定义 base_url | 自动拉取知识库目录树与文档，清理 Lake 注释/提示框，支持图片 OCR |
| 飞书 | App ID / App Secret | 支持 Wiki 节点树、云文档 Docx Blocks（标题/列表/代码/表格/图片 OCR）、Sheets、Bitable |
| 腾讯文档 | Client ID/Secret + OAuth2，或登录态 Cookie | 优先开放平台 OAuth2 + 导出 docx/xlsx；Cookie 模式作为 URL 导入兜底 |

- 凭证使用 **Fernet 加密**存储（密钥由 `APP_SECRET_KEY` 经 HKDF 派生，未配置时持久化到 `app_meta`）。
- 接口与列表响应仅返回掩码信息，不返回明文凭证。
- 同步任务写入 `ingest_jobs`，可通过 `/api/jobs/{id}/events` 获取 SSE 实时进度。
- 单篇失败不会中断整批同步，失败原因记录在数据源与任务中。

## 6. 数据库与迁移

启动时通过幂等迁移自动升级现有 SQLite：

- 新增表：`users`、`knowledge_bases`、`kb_permissions`、`data_sources`、`ingest_jobs`、`message_feedback`、`chunks_fts`
- 扩展字段：`documents.(kb_id/source_id/source_type/external_id/source_url/external_version/content_hash/last_synced_at)`、`sessions.(user_id/kb_ids)`、`query_logs.(user_id/kb_ids/insufficient/feedback)`
- 历史文档的 `kb` 自动映射到 `knowledge_bases`；历史会话归属初始管理员
- SQLite 改为 `threading.local()` 每线程独立连接 + WAL + `busy_timeout=15000`

## 7. 测试与验证

- 后端：`npm run test:backend`（144 用例，含评审修复回归 / 交付能力 / 规模化 / 解析器 fixture / 黄金集评测门禁）
- 前端：`npm run test:frontend`（node:test，渲染与转义安全）
- CI：`.github/workflows/ci.yml`（pytest + build + 前端测试）
- 运维：`scripts/backup.py <dir>` 备份 / `scripts/restore.py <dir> --force` 恢复（先停服务）
- 运维：`scripts/backfill_hashes.py` 补历史文档哈希；`python -m app.purge_logs --days N` 清理日志；`python -m app.rebuild_fts` 重建全文索引
- 交付：见 [工程评审与新人上手指南 §13 交付清单](docs/engineering-review-and-onboarding.md)

```bash
npm run test:backend    # pytest 144 用例：RBAC/限流/锁定、OAuth state、密级历史 scrub、RAG/FTS5、解析器、黄金集评测
npm run test:frontend   # node:test 14 用例：转义/渲染/表格/链接安全
npm run build           # 前端生产构建（路由级分包）
```

并完成过端到端人工验证：语雀 Mock 连接器增量同步、Milvus 编辑/启停/重索引同步、扫描 PDF/PNG OCR、DOCX/XLSX/PPTX 表格解析、多轮对话记忆、SSE 停止生成与中断落库、员工门户与管理后台、模型配置保存/重建/重启恢复。

## 8. 目录结构

```text
ragagent/
├── backend/
│   ├── requirements.txt      # 生产依赖
│   ├── requirements-dev.txt  # 测试依赖（pytest/respx）
│   ├── .env.example
│   ├── app/
│   │   ├── main.py          # FastAPI 入口 / 异常脱敏 / 生命周期
│   │   ├── auth.py          # PBKDF2 / HMAC Token / RBAC 依赖
│   │   ├── config.py        # 环境变量
│   │   ├── db.py            # SQLite 线程本地连接 / 迁移 / FTS5
│   │   ├── ingest.py        # 文档解析 / OCR / 切分 / 向量 / 任务进度
│   │   ├── embeddings.py    # OpenAI 兼容 Embedding + 分批重试 + 降级
│   │   ├── vector_store.py  # Milvus（kb_id 过滤）/ SQLite 向量
│   │   ├── retrieval.py     # FTS5 BM25 + 向量 + RRF + 可选 Reranker
│   │   ├── llm.py           # OpenAI 兼容流式 LLM（仅推理输出不再当答案）
│   │   ├── agent.py         # LangGraph 编排 / 证据门控 / 密级保护 / 拒答
│   │   ├── jobs.py          # 异步任务队列 / SSE 进度 / 定时调度
│   │   ├── services.py      # 统计 / 会话 / 共享服务
│   │   ├── routers/         # auth / users / kbs / sources / jobs / documents / chunks / chat / misc
│   │   └── connectors/      # base / crypto / url_parser / yuque / feishu / tencent_docs / sync_engine
│   ├── tests/
│   ├── tools/               # Vision OCR / 样例生成器
│   └── data/                # SQLite、Milvus Lite、上传源文件
├── frontend/                # Vue 3 + Vue Router 4 + Vite
│   ├── src/router.js
│   ├── src/layouts/         # PortalLayout / AdminLayout
│   ├── src/views/           # Login / EmployeeChat / 管理视图 / admin/*
│   └── src/lib/             # api / auth / nav / format
├── docker/                  # nginx.conf / entrypoint.sh
├── Dockerfile
├── docker-compose.yml
└── docs/screenshots/
```

## 9. 已知边界

- 语雀/飞书/腾讯文档连接器已按开放平台 API 实现并通过 Mock 测试，真实环境需按各平台要求创建应用与授权。
- 腾讯文档不同企业开放平台版本接口存在差异，连接器支持通过 `config.export_url_template` 适配自定义导出地址。
- 本地哈希 Embedding 仅用于无 Key 演示；生产应配置真实 Embedding 与 Reranker。
- 本地 Milvus Lite 适合单机开发；生产请使用独立 Milvus 集群（见 docker-compose）。
- 文档预览对 DOCX/XLSX/PPTX 使用已解析正文文本展示；PDF/图片直接内嵌预览。

## 10. 界面截图

| 员工问答门户 `/chat` | 管理员总览 `/admin/dashboard` |
| --- | --- |
| ![](docs/screenshots/portal.png) | ![](docs/screenshots/dashboard.png) |

| 知识库与密级管理 | 数据源连接器 |
| --- | --- |
| ![](docs/screenshots/knowledge-bases.png) | ![](docs/screenshots/sources.png) |

| 问答日志与反馈 | 上传入库（异步任务） |
| --- | --- |
| ![](docs/screenshots/logs.png) | ![](docs/screenshots/upload.png) |

| 文档管理 | 检索调试 |
| --- | --- |
| ![](docs/screenshots/documents.png) | ![](docs/screenshots/retrieval.png) |

## 11. 开源协议

本项目基于 [MIT License](LICENSE) 开源，© 2026 [charl518](https://github.com/char518)。

---

<a id="english"></a>

# charl's Knowledge Workbench · Enterprise Knowledge Base RAG Agent Platform (V3)

[简体中文](#zh) | **English**

A decoupled front-end / back-end enterprise knowledge base workbench: the whole backend is consolidated on **Python + FastAPI + LangGraph + Milvus**, with **role-based access control (RBAC)** and a dedicated employee Q&A portal, plus online document connectors for **Yuque / Feishu (Wiki + Docx) / Tencent Docs**.

**What it solves**: enterprise policies, processes and product documents are scattered across many systems — hard to find, and answers often lack evidence. This project turns "document parsing / OCR → structured chunking → hybrid retrieval (Milvus vectors + BM25) → evidence gating → cited answers / deep-research reports" into one observable pipeline, and ships per-KB retrieval configuration, query logs, thumbs-down correction feedback and a recall test set — so the knowledge base is configurable, traceable and continuously improvable.

**Highlights**: multi-format & online document ingestion · 7 chunking strategies · per-KB retrieval config · cited multi-turn Q&A and deep research (Agentic RAG) · RBAC and L1–L4 classification protection · Open API (Bearer) · admin console (dashboard / logs / model config / recall tests) · pluggable local / OpenAI-compatible LLM, Embedding and Reranker · one-command Docker Compose deployment.

**Tech stack**: FastAPI + LangGraph + SQLite / PostgreSQL + Milvus + SQLite FTS5 + Vue 3 + Vite + Docker.

> Further reading: [Engineering review & onboarding guide](docs/engineering-review-and-onboarding.md), [Product experience & feature gap analysis (vs RAGFlow / FastGPT / MaxKB)](docs/product-gap-analysis.md) — pipeline principles / data model / API overview / review & optimization checklist / 7-day learning path / troubleshooting FAQ *(docs are written in Chinese)*.
>
> Author: [charl518](https://github.com/char518) · Repo: [char518/charl-knowledge-workbench](https://github.com/char518/charl-knowledge-workbench) · License: [MIT](LICENSE)

![Login page](docs/screenshots/login.png)

## 1. Core Features

- **Quiet Indigo design system**: indigo primary color + hairline borders + layered micro-shadows + pill badges + unified micro-interactions (hover lift / press / focus ring / skeleton shimmer); **⌘K command palette** for global navigation and quick actions
- **Two separate portals**
  - `/chat`: employee Q&A portal (no admin sidebar, KB switcher, cited sources, original-document preview / jump, thumbs up/down feedback, session rename / delete)
  - `/admin/*`: admin console (dashboard, knowledge bases, data sources, upload, documents, chunks, retrieval lab, query logs, members, model config)
- **Minimal RBAC**
  - `admin` / `member` roles, PBKDF2 password hashing, HMAC token + HttpOnly cookie
  - KB visibility (`public` / `restricted`) + per-member grants
  - Sessions are strictly private (even admins can only access their own sessions)
  - Data classification L1–L4: L3/L4 chunks, or KBs with external LLM disabled, block sending raw text to public LLMs
- **Production readiness**
  - Readiness check `/api/admin/readiness` + dashboard health strip (fail / warn / ok + fix hints)
  - Streaming upload to disk + duplicate detection by content hash; document rename / cross-KB move; legacy `.xls` / `.doc` parsing fallbacks
  - Server-side pagination and search for documents and sessions; shared SQLite rate-limit counters + scheduler leader election (safe for multi-worker single node)
  - Read-only load-test script `scripts/loadtest.py` + capacity guide (docs §14)
  - Query log CSV export, retention auto-purge, backup / restore scripts, Prometheus `/api/metrics`
- **Document ingestion**
  - Local upload (multipart async job + SSE progress): PDF, DOCX, XLSX, PPTX, Markdown, TXT, CSV, HTML, images
  - Online documents: Yuque OpenAPI, Feishu Wiki + Docx Blocks + Sheets / Bitable, Tencent Docs OAuth2 / URL import
  - Incremental sync: `SHA-256 + version/updated_at` comparison — zero recompute when unchanged; scheduled sync via `interval:seconds` or 5-field cron
- **Model configuration center**
  - `/admin/model-config`: configure LLM / Embedding / Reranker in one place — enable mode, base URL, model, API key, temperature, timeout, context budget, sensitive-data policy, connection test
  - Takes effect immediately, no restart; config is persisted Fernet-encrypted in `app_meta.model_config_enc`, APIs only return masked keys
  - Changing the Embedding config triggers background re-embedding of all chunks and a Milvus index rebuild, with live progress on the page
  - The employee portal header shows a live `LLM mode` / `Local retrieval mode` badge
- **RAG core**
  - Layered model: Document → Section → Chunk → Vector
  - **7 chunking strategies**: auto / by headings / semantic grouping / fixed window / table-first / **QA pairs** (extracted from Q/A markers or question–answer tables, atomic protection, embedded by question — cf. FastGPT) / **parent–child chunks** (~1200-char parent keeps context, ~320-char children are retrieved, a hit returns the parent — cf. Dify)
  - **per-KB retrieval config**: each KB can set retrieval mode / TopK / score threshold / RRF-K / rerank switch (KB edit page); applies automatically to single-KB chat and deep research; explicit request params take precedence; the retrieval lab supports "follow KB config" verification
  - **Tuning loop**: `/admin/recall-tests` recall test set (expected docs / keywords → hit-rate report + history replay, follows KB retrieval config); employee 👎 → admin corrects the answer → one click to save it into the KB as QA knowledge
  - **Tag / metadata filtering**: document tags (≤20) and metadata, AND-filter pushed down into retrieval; `tags` supported by chat / research / retrieval lab
  - **Q&A experience**: hit-term highlighting in sources, 3 clickable follow-up suggestions after each answer, KB-level fallback message, QA direct reply (high-confidence QA pairs bypass the LLM and return the canonical answer)
  - **Operational visibility**: log page "login audit" (login / lockout / password-change trail) and "usage stats" (per-day / per-user question volume, refusal rate, tokens, cost estimate)
  - **Visual chunk editing**: the "boundary view" on the chunk page shows chunk boundaries in original order, supporting split at sentence end / merge neighbours / move boundaries both ways, with instant index rebuild; QA / parent / table chunks are protected from splitting or merging
  - **Open API**: `/admin/api-keys` manages API keys (hashed storage, one-time plaintext, scope / KB grants, rate limit, expiry, rotation); `/api/v1/retrieval|chat|kbs|documents` for OA / ticket systems via Bearer; OpenAPI docs at `/docs`
  - Hybrid retrieval: Milvus COSINE vectors + SQLite **FTS5 (jieba tokenizer) BM25** + RRF fusion; query terms are filtered of single-character function words and short numbers, candidates are expanded, and weighted keyword coverage picks evidence while dropping chunks that only match generic words
  - Optional Reranker: `none | openai_compatible | jina`
  - LangGraph Agent: `understand → retrieve → prefetch → compose`; refuses to answer when evidence is insufficient
  - **DeepResearch / Agentic RAG**: "deep research" toggle in chat — `Plan sub-questions → multi-round hybrid retrieval → Reflect and fill gaps → report-level answer`, with round / query / time-budget guardrails and classification protection against external LLM leakage; the research process (sub-question coverage / rounds / gaps) is visualized live and persisted for replay; falls back to multi-query retrieval + local extractive report when no LLM is configured (`/api/research` SSE, see engineering review doc §15)
  - Real LLM: OpenAI-compatible `/chat/completions` streaming (OpenAI / DeepSeek / Qwen / vLLM / Ollama); falls back to local extractive answers without a key; the prompt distinguishes "not mentioned in this round's references" from "not in the knowledge base"; history is only used for coreference resolution; citations are validated and cleaned
  - Provenance: Chunk ID, document, KB, page, section, original link, vector / BM25 / fused scores; sources are marked cited / uncited; query logs record total latency including generation and evidence-coverage confidence

## 2. Architecture

```text
Frontend (Vue 3 + Vue Router)
  /login          Login.vue
  /chat/:id?      PortalLayout + EmployeeChat (employee Q&A portal)
  /admin/*        AdminLayout + AppSidebar (admin console)
        │  JSON / SSE (Bearer + HttpOnly Cookie)
        ▼
FastAPI Backend (backend/app)
  auth / users / kbs / sources / jobs / documents / chunks / retrieval / chat
  ├── LangGraph Agent (query rewrite → hybrid+FTS5 → prefetch → LLM / local)
  ├── Ingest Pipeline (PyMuPDF / python-docx / openpyxl / python-pptx / Vision OCR / RapidOCR)
  ├── Jobs (ingest_jobs + ThreadPool + SSE + scheduled sync)
  └── Connectors (yuque / feishu / tencent_docs + sync_engine + Fernet-encrypted credentials)
        │
        ├── SQLite (main data + FTS5 + jobs / users / permissions / logs)
        ├── Milvus (Milvus Lite or remote cluster, kb_id scalar filtering)
        └── LLM / Embedding (OpenAI-compatible APIs, automatic fallback without keys)
```

## 3. Quick Start

Requirements: Node.js 22+, Python 3.12 (or 3.11). macOS provides full Vision OCR; Linux/Docker can use Tesseract / RapidOCR.

```bash
npm run setup     # create backend/.venv, install Python / frontend deps (incl. dev deps)
npm run dev       # dev mode: FastAPI (8787) + Vite (5173, /api proxy)
# or single-port mode (recommended for demos / delivery):
npm run build && npm run start:backend   # only port 8787, UI + API served from the same origin
npm run seed      # optional: inject demo documents and sample sessions (SEED=0 by default, no auto seed)
```

Open http://localhost:5173:

1. Unauthenticated visits redirect to `/login`.
2. On first start without `ADMIN_PASSWORD`, a random admin password is printed once in the backend log; you can also set `ADMIN_USERNAME` / `ADMIN_PASSWORD` in `backend/.env` to fix the initial account.
3. With `SEED_DEMO_USERS=1`, a demo member `staff / StaffDemo123!` is created as well.
4. Members land on `/chat`; admins land on the console and can switch via "Admin console ↗" in the header.

### Separate front-end / back-end deployment

```bash
npm run build                                       # frontend/dist
VITE_API_BASE=https://api.example.com npm run build # point to a standalone backend
npm run start:backend                               # uvicorn 0.0.0.0:8787
```

### Docker Compose (App + standalone Milvus)

```bash
ADMIN_PASSWORD='choose-a-strong-password' docker compose up -d --build
# open http://localhost:8080
```

Includes: multi-stage Nginx frontend + FastAPI backend, plus a standalone Milvus service.

## 4. Configure a Real LLM / Embedding / Milvus

Copy `backend/.env.example` to `backend/.env`:

```bash
# LLM (OpenAI-compatible)
LLM_ENABLED=auto
LLM_API_KEY=sk-...
LLM_BASE_URL=https://api.openai.com/v1
LLM_MODEL=gpt-4o-mini

# Embedding
EMBEDDING_PROVIDER=auto
EMBEDDING_API_KEY=sk-...
EMBEDDING_MODEL=text-embedding-3-small

# Vector store: auto = prefer Milvus, fall back to SQLite
VECTOR_BACKEND=auto
MILVUS_URI=./data/milvus.db          # local Milvus Lite
# MILVUS_URI=http://127.0.0.1:19530  # remote Milvus

# Auth & classification
ADMIN_USERNAME=admin
ADMIN_PASSWORD=
SEED_DEMO_USERS=0
LLM_ALLOW_SENSITIVE_EXTERNAL=0
CORS_ORIGINS=http://localhost:5173

# Optional Reranker
RERANKER_PROVIDER=none               # none | openai_compatible | jina
RERANKER_MODEL=BAAI/bge-reranker-v2-m3
```

- `SEED=0` by default injects no demo data; run `npm run seed` (or `SEED=1`) for a demo dataset.
- Without an LLM: automatically falls back to local extractive answers — a fully functional offline demo.
- Switching the Embedding model: the signature is detected on startup, all chunk vectors are recomputed and the Milvus index is rebuilt.
- A failing remote Embedding probe never blocks startup: the vector service is marked degraded and vector recall is skipped during retrieval.

### 4.1 Model Configuration in the Admin Console (recommended)

After logging in as admin, open `/admin/model-config` to adjust all three model groups online without editing `.env` or restarting:

| Group | Configurable | Notes |
| --- | --- | --- |
| LLM | enable mode `auto / on / off`, base URL, model, API key, temperature, timeout, context budget, sensitive-data toggle | Compatible with OpenAI / DeepSeek / Qwen / Ollama / vLLM and other OpenAI-compatible APIs |
| Embedding | provider `auto / openai / hash`, base URL, model, API key | Saving triggers background re-embedding of all chunks and a vector index rebuild |
| Reranker | provider `none / openai_compatible / jina`, base URL, model, API key, top N | Optional second-stage reranking after hybrid retrieval |

- Each group has a "Test connection" button (uses the current form values, nothing is persisted) and its own "Save ... config" button; "Save all" sits at the top of the page.
- Unsaved changes raise an "unsaved" hint and guard against accidental navigation (confirmation before leaving); a successful test also reminds you to save.
- When LLM mode is `auto` without an API key, the page explicitly warns that it will not be enabled and suggests "force enable"; if the connection test passes without a key it switches to "force enable" and asks you to save.
- API keys are Fernet-encrypted in `app_meta.model_config_enc`; APIs only return a `****last4` mask; leaving the input empty keeps the existing key, ticking "clear" removes it.
- Saved console config is loaded automatically after restarts and overrides same-named `.env` values; to go back to pure environment-variable management, clear keys in the page, or delete the `model_config_enc` record in the `app_meta` table.
- Without an LLM (or when mode is `off`), the employee header shows "Local retrieval mode"; once enabled it shows "LLM mode" and the model name.

## 5. Online Document Connectors

Configure data sources in `/admin/sources`, choose a target KB, then sync manually or schedule sync.

| Platform | Credentials | Notes |
| --- | --- | --- |
| Yuque | Token / custom base_url | Pulls the KB table of contents and documents, cleans Lake comments / callouts, supports image OCR |
| Feishu | App ID / App Secret | Supports Wiki node trees, Docx Blocks (headings / lists / code / tables / image OCR), Sheets, Bitable |
| Tencent Docs | Client ID/Secret + OAuth2, or session cookie | Prefers Open Platform OAuth2 + docx/xlsx export; cookie mode falls back to URL import |

- Credentials are stored **Fernet-encrypted** (key derived from `APP_SECRET_KEY` via HKDF; persisted to `app_meta` when unset).
- API and list responses only return masked credential info, never plaintext.
- Sync jobs are written to `ingest_jobs`; live progress is available via SSE at `/api/jobs/{id}/events`.
- A single failing document does not abort the whole sync; the reason is recorded on the data source and the job.

## 6. Database & Migrations

Idempotent migrations upgrade existing SQLite automatically on startup:

- New tables: `users`, `knowledge_bases`, `kb_permissions`, `data_sources`, `ingest_jobs`, `message_feedback`, `chunks_fts`
- Added columns: `documents.(kb_id/source_id/source_type/external_id/source_url/external_version/content_hash/last_synced_at)`, `sessions.(user_id/kb_ids)`, `query_logs.(user_id/kb_ids/insufficient/feedback)`
- Legacy `kb` values are mapped to `knowledge_bases`; legacy sessions belong to the initial admin
- SQLite now uses one connection per thread via `threading.local()` + WAL + `busy_timeout=15000`

## 7. Tests & Verification

- Backend: `npm run test:backend` (144 tests: review-fix regressions / delivery capabilities / scale / parser fixtures / golden-set eval gate)
- Frontend: `npm run test:frontend` (node:test, rendering and escaping safety)
- CI: `.github/workflows/ci.yml` (pytest + build + frontend tests)
- Ops: `scripts/backup.py <dir>` backup / `scripts/restore.py <dir> --force` restore (stop the service first)
- Ops: `scripts/backfill_hashes.py` backfill document hashes; `python -m app.purge_logs --days N` purge logs; `python -m app.rebuild_fts` rebuild the full-text index
- Delivery: see [Engineering review & onboarding guide §13 delivery checklist](docs/engineering-review-and-onboarding.md)

```bash
npm run test:backend    # pytest 144 cases: RBAC / rate limit / lockout, OAuth state, classification history scrub, RAG/FTS5, parsers, golden-set eval
npm run test:frontend   # node:test 14 cases: escaping / rendering / tables / link safety
npm run build           # production frontend build (route-level code splitting)
```

End-to-end manual verification has also been performed: Yuque mock connector incremental sync, Milvus edit / enable-disable / reindex sync, scanned PDF/PNG OCR, DOCX/XLSX/PPTX table parsing, multi-turn memory, SSE stop-generation and interruption persistence, employee portal and admin console, model config save / rebuild / restart recovery.

## 8. Directory Structure

```text
ragagent/
├── backend/
│   ├── requirements.txt      # runtime dependencies
│   ├── requirements-dev.txt  # test dependencies (pytest / respx)
│   ├── .env.example
│   ├── app/
│   │   ├── main.py          # FastAPI entry / error sanitizing / lifespan
│   │   ├── auth.py          # PBKDF2 / HMAC token / RBAC dependencies
│   │   ├── config.py        # environment variables
│   │   ├── db.py            # SQLite thread-local connections / migrations / FTS5
│   │   ├── ingest.py        # parsing / OCR / chunking / vectors / job progress
│   │   ├── embeddings.py    # OpenAI-compatible Embedding + batch retry + fallback
│   │   ├── vector_store.py  # Milvus (kb_id filter) / SQLite vectors
│   │   ├── retrieval.py     # FTS5 BM25 + vectors + RRF + optional Reranker
│   │   ├── llm.py           # OpenAI-compatible streaming LLM (reasoning output is not treated as answer)
│   │   ├── agent.py         # LangGraph orchestration / evidence gating / classification guard / refusal
│   │   ├── jobs.py          # async job queue / SSE progress / scheduler
│   │   ├── services.py      # stats / sessions / shared services
│   │   ├── routers/         # auth / users / kbs / sources / jobs / documents / chunks / chat / misc
│   │   └── connectors/      # base / crypto / url_parser / yuque / feishu / tencent_docs / sync_engine
│   ├── tests/
│   ├── tools/               # Vision OCR / sample generator
│   └── data/                # SQLite, Milvus Lite, uploaded source files
├── frontend/                # Vue 3 + Vue Router 4 + Vite
│   ├── src/router.js
│   ├── src/layouts/         # PortalLayout / AdminLayout
│   ├── src/views/           # Login / EmployeeChat / admin views / admin/*
│   └── src/lib/             # api / auth / nav / format
├── docker/                  # nginx.conf / entrypoint.sh
├── Dockerfile
├── docker-compose.yml
└── docs/screenshots/
```

## 9. Known Limitations

- Yuque / Feishu / Tencent Docs connectors are implemented against the open-platform APIs and covered by mock tests; a real deployment needs apps and authorization configured on each platform.
- Tencent Docs APIs differ across enterprise open-platform versions; the connector adapts via `config.export_url_template`.
- The local hash Embedding is a demo fallback only; production should configure a real Embedding model and Reranker.
- Milvus Lite is suitable for single-node development; production should use a standalone Milvus cluster (see docker-compose).
- Document preview renders parsed text for DOCX / XLSX / PPTX; PDFs and images are embedded directly.

## 10. Screenshots

| Employee Q&A portal `/chat` | Admin dashboard `/admin/dashboard` |
| --- | --- |
| ![](docs/screenshots/portal.png) | ![](docs/screenshots/dashboard.png) |

| Knowledge bases & classification | Data source connectors |
| --- | --- |
| ![](docs/screenshots/knowledge-bases.png) | ![](docs/screenshots/sources.png) |

| Query logs & feedback | Upload ingestion (async jobs) |
| --- | --- |
| ![](docs/screenshots/logs.png) | ![](docs/screenshots/upload.png) |

| Document management | Retrieval lab |
| --- | --- |
| ![](docs/screenshots/documents.png) | ![](docs/screenshots/retrieval.png) |

## 11. License

This project is open-sourced under the [MIT License](LICENSE), © 2026 [charl518](https://github.com/char518).
