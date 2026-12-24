<a id="zh"></a>

<p align="center">
  <img src="docs/screenshots/portal.png" alt="charl 的知识助手 · 问答门户" width="900">
</p>

<h1 align="center">charl 的知识工作台</h1>

<p align="center">
  <b>企业知识库 · RAG Agent 工作台（V3）</b><br>
  <sub>文档解析 / OCR → 结构化切分 → 混合检索 → 证据门控 → 带引用的问答与深度研究报告</sub>
</p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-4f5ae8?style=flat-square" alt="License"></a>
  <img src="https://img.shields.io/badge/Python-3.12-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python">
  <img src="https://img.shields.io/badge/Node.js-22-5FA04E?style=flat-square&logo=nodedotjs&logoColor=white" alt="Node.js">
  <img src="https://img.shields.io/badge/FastAPI-Backend-009688?style=flat-square&logo=fastapi&logoColor=white" alt="FastAPI">
  <img src="https://img.shields.io/badge/LangGraph-Agent-1C3C3C?style=flat-square" alt="LangGraph">
  <img src="https://img.shields.io/badge/Milvus-Vector-00A1EA?style=flat-square" alt="Milvus">
  <img src="https://img.shields.io/badge/Vue-3-4FC08D?style=flat-square&logo=vuedotjs&logoColor=white" alt="Vue 3">
</p>

<p align="center">
  <img src="https://img.shields.io/github/stars/char518/charl-knowledge-workbench?style=flat-square&color=4f5ae8&logo=github" alt="Stars">
  <img src="https://img.shields.io/github/last-commit/char518/charl-knowledge-workbench?style=flat-square&color=4f5ae8" alt="Last commit">
  <img src="https://img.shields.io/github/languages/top/char518/charl-knowledge-workbench?style=flat-square&color=4f5ae8" alt="Top language">
</p>

<p align="center">
  <b>简体中文</b> · <a href="#english">English</a>
</p>

---

**把散落各处的文档，变成有据可查的答案。**

企业的制度、流程、产品文档散落在多个系统，员工查找费时、回答缺少依据。本项目把 **文档解析 / OCR → 结构化切分 → 混合检索（Milvus 向量 + BM25）→ 证据门控 → 带引用的问答 / 深度研究报告** 做成一条可观测的完整链路，并内置知识库检索配置、问答日志、赞踩纠正回流与召回测试集，让知识库**可配置、可追溯、可持续优化**。

<p align="center">
  <sub>
    <a href="#亮点">亮点</a> · <a href="#界面预览">界面预览</a> · <a href="#快速开始">快速开始</a> · <a href="#架构">架构</a> · <a href="#配置">配置</a> · <a href="#连接器">连接器</a> · <a href="#测试">测试</a> · <a href="#目录结构">目录结构</a> · <a href="#已知边界">已知边界</a> · <a href="#许可">许可</a>
  </sub>
</p>

> **深入阅读**：[工程评审与新人上手指南](docs/engineering-review-and-onboarding.md) · [产品体验与功能差距分析（对标 RAGFlow / FastGPT / MaxKB）](docs/product-gap-analysis.md) · [2026-12 生产标准评审整改](docs/production-review-fixes-2026-12.md)

## 亮点

### 有据可查的问答体验

- **双门户**：`/chat` 员工问答门户（无管理侧栏、知识库 / 标签筛选、参考来源抽屉、原文预览与跳转、赞踩反馈、会话重命名 / 删除）；`/admin/*` 管理后台（总览、知识库、数据源、上传、文档、Chunk、检索调试、问答日志、成员、模型配置、开放 API、钉钉 / 飞书、品牌外观）。
- **引用与溯源**：来源卡片展示文档、页码、章节、原文片段以及向量 / BM25 / 融合分，并标注「已引用 / 未引用」；回答中的命中词自动高亮。
- **不臆测**：LangGraph Agent 按 `understand → retrieve → prefetch → compose` 执行，证据门控不通过直接拒答（支持知识库级自定义兜底话术），并给出可尝试的方向。
- **多轮追问**：追问自动锚定最近一条完整的主题问句做指代补全（「那二线城市呢？」→ 补全首轮主题）；回答后附 3 条可点击的追问建议。
- **QA 直返**：高置信问答对命中时绕过 LLM 直接返回标准答案。
- **界面与交互**：Quiet Indigo 设计系统（靛蓝主色 + 发丝边框 + 分层微阴影 + 胶囊徽章）；<kbd>⌘</kbd> + <kbd>K</kbd> 全局命令面板；路由级懒加载，员工端不下载管理后台代码。

### 检索与调优

- **混合检索**：Milvus COSINE 向量 + SQLite **FTS5（jieba 分词）BM25** + RRF 融合；查询词自动过滤单字虚词与短数字，扩大候选后用加权关键词覆盖度筛选证据，并剔除只命中泛词的噪声片段。
- **per-KB 检索配置**：每个知识库可配 检索模式 / TopK / 相似度阈值 / RRF-K / 重排开关；单库问答与深度研究自动生效，请求显式参数优先；检索调试页支持「跟随知识库配置」验证。
- **7 种切分策略**：自动 / 章节结构 / 语义聚合 / 固定窗口 / 表格优先 / **QA 问答对**（对标 FastGPT）/ **父子分段**（约 1200 字父块存上下文、约 320 字子块检索，命中返回父块，对标 Dify）。
- **切分可视化干预**：Chunk 页「边界视图」按原文顺序展示切分状态，支持句末拆分、相邻合并、双向移动边界，索引即时重建；QA / 父块 / 表格保护性禁拆合。
- **调优闭环**：`/admin/recall-tests` 召回测试集（期望文档 / 关键词 → 命中率报表 + 历史回放）；员工 👎 → 管理员纠正回答 → 一键沉淀为 QA 知识回流知识库。
- **检索调试**：`/admin/retrieval` 展示向量 / BM25 / RRF 明细，以及「证据门控诊断」——关键主题词命中 / 缺失与拒答原因一目了然。
- **可选 Reranker**：`none | openai_compatible | jina`。
- **标签 / 元数据过滤**：文档标签（≤20）与元数据，AND 过滤下推到检索层；聊天 / 深度研究 / 检索调试均支持 `tags` 参数。

### 深度研究（Agentic RAG）

- 聊天页「深度研究」开关：`Plan 拆解子问题 → 多轮混合检索 → Reflect 评估补检 → 报告级回答`。
- 轮数 / 查询数 / 时间预算护栏，密级外发保护；研究过程（子问题覆盖 / 轮次 / 缺口）实时可视化并落库可回放。
- 未配置 LLM 时自动降级为多路检索 + 本地抽取报告（`/api/research` SSE）。

### 文档接入

- **本地上传**（multipart 异步任务 + SSE 进度）：PDF、DOCX、XLSX、PPTX、Markdown、TXT、CSV、HTML、图片；流式落盘 + 同内容去重；扫描件走 OCR（macOS Vision / Tesseract / RapidOCR）；legacy `.xls` / `.doc` 解析回退。
- **在线文档**：语雀 OpenAPI、飞书 Wiki + Docx Blocks + Sheets / Bitable、腾讯文档 OAuth2 / URL 导入。
- **增量同步**：`SHA-256 + version/updated_at` 比对，无变化零重算；定时同步支持 `interval:秒` 或 5 段 cron。
- **真实 LLM**：OpenAI 兼容 `/chat/completions` 流式输出（OpenAI / DeepSeek / 通义 / vLLM / Ollama），无 Key 时回退本地抽取式回答；Prompt 区分「本轮参考资料未提及」与「知识库没有」，历史消息只用于理解指代，输出会校验 / 清理越界引用。

### 模型配置中心

- `/admin/model-config` 在线配置 **LLM / Embedding / Reranker**（启用模式、Base URL、模型、API Key、温度、超时、上下文预算、密级外发开关、连接测试），保存即生效、无需重启。
- 配置 Fernet 加密持久化到 `app_meta.model_config_enc`，接口只返回 `****后四位` 掩码。
- 修改 Embedding 配置自动后台重算全部 Chunk 向量并重建 Milvus 索引，页面实时展示进度。
- 员工端顶部实时显示 `LLM 模式` / `本地检索模式` 状态标签。

### 企业级与运营

- **RBAC**：`admin` / `member` 双角色、PBKDF2 密码、HMAC Token + HttpOnly Cookie；知识库可见性（public / restricted）+ 成员授权；会话严格个人隔离（管理员也只能访问本人会话）。
- **密级保护**：L1–L4 数据分级；L3/L4 或禁止外发知识库自动阻断向公网 LLM 发送原文。
- **生产就绪体检**：`/api/admin/readiness` + 总览看板体检条（fail / warn / ok + 修复指引），默认折叠不挤压核心 KPI。
- **可观测**：问答日志 / 登录审计 / 用量统计（按日 / 按用户问题量、拒答率、tokens、成本估算）、CSV 导出、保留期自动清理、Prometheus `/api/metrics`。
- **限流与审计**：登录失败锁定、统一错误提示、上传 / 提问限流；SQLite 共享计数 + 调度器 leader 选举（单节点多 worker 安全）。
- **开放 API**：`/admin/api-keys` 管理 API Key（哈希存储、一次性明文、scope / KB 授权、限流、过期、轮换）；`/api/v1/retrieval|chat|kbs|documents` 供 OA / 工单等业务系统 Bearer 调用，OpenAPI 文档 `/docs`。
- **运维**：文档 / 会话服务端分页与搜索、备份与恢复脚本、文档哈希回填、日志清理、FTS 重建、只读压测脚本 `scripts/loadtest.py`；Docker Compose 一键部署。

## 界面预览

| 登录页 `/login` | 管理员总览 `/admin/dashboard` |
| :---: | :---: |
| [![登录页](docs/screenshots/login.png)](docs/screenshots/login.png) | [![管理员总览](docs/screenshots/dashboard.png)](docs/screenshots/dashboard.png) |

| 知识库与密级管理 `/admin/kbs` | 数据源连接器 `/admin/sources` |
| :---: | :---: |
| [![知识库管理](docs/screenshots/knowledge-bases.png)](docs/screenshots/knowledge-bases.png) | [![数据源管理](docs/screenshots/sources.png)](docs/screenshots/sources.png) |

| 问答日志与用量 `/admin/logs` | 上传入库（异步任务）`/admin/upload` |
| :---: | :---: |
| [![问答日志](docs/screenshots/logs.png)](docs/screenshots/logs.png) | [![上传入库](docs/screenshots/upload.png)](docs/screenshots/upload.png) |

| 文档管理 `/admin/documents` | 检索调试（证据门控诊断）`/admin/retrieval` |
| :---: | :---: |
| [![文档管理](docs/screenshots/documents.png)](docs/screenshots/documents.png) | [![检索调试](docs/screenshots/retrieval.png)](docs/screenshots/retrieval.png) |

## 快速开始

**环境要求**：Node.js 22+、Python 3.12（或 3.11）；macOS 可获得完整 Vision OCR，Linux / Docker 可使用 Tesseract / RapidOCR。

```bash
npm run setup     # 创建 backend/.venv，安装 Python / 前端依赖（含 dev 依赖）
npm run dev       # 开发模式：FastAPI (8787) + Vite (5173，/api 代理)

# 或单端口模式（演示 / 交付推荐）
npm run build && npm run start:backend   # 仅 8787 一个端口，UI + API 同源托管

npm run seed      # 可选：注入演示文档与示例会话（默认 SEED=0 不自动注入）
```

打开 <http://localhost:5173>：

1. 未登录会跳转 `/login`；
2. 首次启动且未配置 `ADMIN_PASSWORD` 时，后端启动日志会打印一次随机管理员密码；也可在 `backend/.env` 设置 `ADMIN_USERNAME` / `ADMIN_PASSWORD` 固定初始账号；
3. 设置 `SEED_DEMO_USERS=1` 会额外初始化演示普通员工 `staff / StaffDemo123!`；
4. 普通员工登录后进入 `/chat`；管理员登录后进入后台，也可从顶部「管理后台 ↗」切换。

<details>
<summary><b>前端与后端分开部署</b></summary>

```bash
npm run build                                       # frontend/dist
VITE_API_BASE=https://api.example.com npm run build # 指向独立后端
npm run start:backend                               # uvicorn 0.0.0.0:8787
```

</details>

<details>
<summary><b>Docker Compose（App + 独立 Milvus）</b></summary>

```bash
ADMIN_PASSWORD='请设置强密码' docker compose up -d --build
# 访问 http://localhost:8080
```

包含：多阶段构建的 Nginx 前端 + FastAPI 后端，以及独立 Milvus standalone 服务。

</details>

## 架构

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
        ├── SQLite（主数据 + FTS5 + 任务 / 用户 / 权限 / 日志）
        ├── Milvus（Milvus Lite 或远程集群，kb_id 标量过滤）
        └── LLM / Embedding（OpenAI 兼容接口，无 Key 自动降级）
```

> 分层模型：**Document → Section → Chunk → Vector**；主数据（`db.py`）与向量副本（`vector_store.py`）解耦，支持 Milvus Lite / 远程 Milvus / SQLite 向量三种后端。

## 配置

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

<details>
<summary><b>4.1 管理后台模型配置（推荐，无需改 .env）</b></summary>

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

</details>

## 连接器

在 `/admin/sources` 配置数据源，选择目标知识库后即可手动同步或配置定时同步。

| 平台 | 凭证 | 说明 |
| --- | --- | --- |
| 语雀 | Token / 自定义 base_url | 自动拉取知识库目录树与文档，清理 Lake 注释 / 提示框，支持图片 OCR |
| 飞书 | App ID / App Secret | 支持 Wiki 节点树、云文档 Docx Blocks（标题 / 列表 / 代码 / 表格 / 图片 OCR）、Sheets、Bitable |
| 腾讯文档 | Client ID/Secret + OAuth2，或登录态 Cookie | 优先开放平台 OAuth2 + 导出 docx/xlsx；Cookie 模式作为 URL 导入兜底 |

- 凭证使用 **Fernet 加密**存储（密钥由 `APP_SECRET_KEY` 经 HKDF 派生，未配置时持久化到 `app_meta`）。
- 接口与列表响应仅返回掩码信息，不返回明文凭证。
- 同步任务写入 `ingest_jobs`，可通过 `/api/jobs/{id}/events` 获取 SSE 实时进度。
- 单篇失败不会中断整批同步，失败原因记录在数据源与任务中。

## 测试

- **后端**：`npm run test:backend` —— 144 用例，覆盖评审修复回归 / 交付能力 / 规模化 / 解析器 fixture / 黄金集评测门禁。
- **前端**：`npm run test:frontend` —— 14 用例（node:test，转义 / 渲染 / 表格 / 链接安全）。
- **CI**：`.github/workflows/ci.yml`（pytest + build + 前端测试 + docker smoke）。
- **交付**：见 [工程评审与新人上手指南 §13 交付清单](docs/engineering-review-and-onboarding.md)。

```bash
npm run test:backend    # pytest 144 用例：RBAC / 限流 / 锁定、OAuth state、密级历史 scrub、RAG / FTS5、解析器、黄金集评测
npm run test:frontend   # node:test 14 用例：转义 / 渲染 / 表格 / 链接安全
npm run build           # 前端生产构建（路由级分包）
```

并完成过端到端人工验证：语雀 Mock 连接器增量同步、Milvus 编辑 / 启停 / 重索引同步、扫描 PDF / PNG OCR、DOCX / XLSX / PPTX 表格解析、多轮对话记忆、SSE 停止生成与中断落库、员工门户与管理后台、模型配置保存 / 重建 / 重启恢复。

**运维脚本**：`scripts/backup.py <dir>` 备份 / `scripts/restore.py <dir> --force` 恢复（先停服务）；`scripts/backfill_hashes.py` 补历史文档哈希；`python -m app.purge_logs --days N` 清理日志；`python -m app.rebuild_fts` 重建全文索引；`scripts/loadtest.py` 只读压测。

## 目录结构

<details>
<summary>展开查看目录树</summary>

```text
ragagent/
├── backend/
│   ├── requirements.txt      # 生产依赖
│   ├── requirements-dev.txt  # 测试依赖（pytest / respx）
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
│   │   ├── llm.py           # OpenAI 兼容流式 LLM（推理输出不再当答案）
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

</details>

## 已知边界

- 语雀 / 飞书 / 腾讯文档连接器已按开放平台 API 实现并通过 Mock 测试，真实环境需按各平台要求创建应用与授权。
- 腾讯文档不同企业开放平台版本接口存在差异，连接器支持通过 `config.export_url_template` 适配自定义导出地址。
- 本地哈希 Embedding 仅用于无 Key 演示；生产应配置真实 Embedding 与 Reranker。
- 本地 Milvus Lite 适合单机开发；生产请使用独立 Milvus 集群（见 docker-compose）。
- 文档预览对 DOCX / XLSX / PPTX 使用已解析正文文本展示；PDF / 图片直接内嵌预览。

## 许可

本项目基于 [MIT License](LICENSE) 开源，© 2026 [charl518](https://github.com/char518)。

<p align="center">
  <sub>如果这个项目对你有帮助，欢迎 Star ⭐ · <a href="https://github.com/char518">@charl518</a></sub>
</p>

---

<a id="english"></a>

<h1 align="center">charl's Knowledge Workbench</h1>

<p align="center">
  <b>Enterprise Knowledge Base · RAG Agent Platform (V3)</b><br>
  <sub>Document parsing / OCR → structured chunking → hybrid retrieval → evidence gating → cited answers &amp; deep-research reports</sub>
</p>

<p align="center">
  <a href="#zh">简体中文</a> · <b>English</b>
</p>

---

**Turn scattered documents into answers you can verify.**

Enterprise policies, processes and product documents live in many systems — hard to find, and answers often lack evidence. This project turns **document parsing / OCR → structured chunking → hybrid retrieval (Milvus vectors + BM25) → evidence gating → cited answers / deep-research reports** into one observable pipeline, and ships per-KB retrieval configuration, query logs, thumbs-down correction feedback and a recall test set — so the knowledge base is **configurable, traceable and continuously improvable**.

<p align="center">
  <sub>
    <a href="#highlights">Highlights</a> · <a href="#screenshots">Screenshots</a> · <a href="#quick-start">Quick Start</a> · <a href="#architecture">Architecture</a> · <a href="#configuration">Configuration</a> · <a href="#connectors">Connectors</a> · <a href="#tests">Tests</a> · <a href="#project-structure">Project Structure</a> · <a href="#known-limitations">Known Limitations</a> · <a href="#license">License</a>
  </sub>
</p>

> **Further reading**: [Engineering review & onboarding guide](docs/engineering-review-and-onboarding.md) · [Product experience & feature gap analysis](docs/product-gap-analysis.md) · [Production review fixes (2026-12)](docs/production-review-fixes-2026-12.md)

## Highlights

### Q&A experience you can verify

- **Two portals**: `/chat` employee Q&A portal (no admin sidebar, KB / tag filters, source drawer, original-document preview & jump, thumbs up/down feedback, session rename / delete); `/admin/*` admin console (dashboard, knowledge bases, data sources, upload, documents, chunks, retrieval lab, query logs, members, model config, open API, IM bots, branding).
- **Citations & provenance**: source cards show document, page, section, snippet and vector / BM25 / fused scores, marked cited / uncited; hit terms are highlighted in the answer.
- **No guessing**: the LangGraph Agent runs `understand → retrieve → prefetch → compose`; when the evidence gate fails it refuses outright (with optional per-KB fallback text) and suggests next steps.
- **Multi-turn follow-ups**: follow-up questions are rewritten by anchoring to the latest complete topic question ("what about tier-2 cities?" → completes the original topic); 3 clickable follow-up suggestions after each answer.
- **QA direct reply**: high-confidence QA pairs bypass the LLM and return the canonical answer.
- **Interface & interaction**: Quiet Indigo design system (indigo primary + hairline borders + layered micro-shadows + pill badges); <kbd>⌘</kbd> + <kbd>K</kbd> command palette; route-level lazy loading so the portal never downloads admin code.

### Retrieval & tuning

- **Hybrid retrieval**: Milvus COSINE vectors + SQLite **FTS5 (jieba tokenizer) BM25** + RRF fusion; query terms are filtered of single-character function words and short numbers, candidates are expanded, weighted keyword coverage picks evidence and drops chunks that only match generic words.
- **per-KB retrieval config**: each KB can set retrieval mode / TopK / score threshold / RRF-K / rerank switch; applies automatically to single-KB chat and deep research; explicit request params take precedence; the retrieval lab supports "follow KB config" verification.
- **7 chunking strategies**: auto / by headings / semantic grouping / fixed window / table-first / **QA pairs** (cf. FastGPT) / **parent–child chunks** (~1200-char parent keeps context, ~320-char children are retrieved and a hit returns the parent — cf. Dify).
- **Visual chunk editing**: the "boundary view" shows chunk boundaries in original order and supports split at sentence end, merge neighbours and move boundaries both ways, with instant index rebuild; QA / parent / table chunks are protected from splitting or merging.
- **Tuning loop**: `/admin/recall-tests` recall test set (expected docs / keywords → hit-rate report + history replay); employee 👎 → admin corrects the answer → one click to save it into the KB as QA knowledge.
- **Retrieval lab**: `/admin/retrieval` shows vector / BM25 / RRF details plus an **evidence-gate diagnosis** — matched / missing key terms and the exact refusal reason.
- **Optional Reranker**: `none | openai_compatible | jina`.
- **Tag / metadata filtering**: document tags (≤20) and metadata, AND-filter pushed down into retrieval; `tags` supported by chat / deep research / retrieval lab.

### DeepResearch (Agentic RAG)

- "Deep research" toggle in chat: `Plan sub-questions → multi-round hybrid retrieval → Reflect and fill gaps → report-level answer`.
- Round / query / time-budget guardrails and classification protection against external LLM leakage; the research process (sub-question coverage / rounds / gaps) is visualized live and persisted for replay.
- Falls back to multi-query retrieval + local extractive report when no LLM is configured (`/api/research` SSE).

### Document ingestion

- **Local upload** (multipart async job + SSE progress): PDF, DOCX, XLSX, PPTX, Markdown, TXT, CSV, HTML, images; streaming to disk + duplicate detection by content hash; scanned files go through OCR (macOS Vision / Tesseract / RapidOCR); legacy `.xls` / `.doc` parsing fallbacks.
- **Online documents**: Yuque OpenAPI, Feishu Wiki + Docx Blocks + Sheets / Bitable, Tencent Docs OAuth2 / URL import.
- **Incremental sync**: `SHA-256 + version/updated_at` comparison — zero recompute when unchanged; scheduled sync via `interval:seconds` or 5-field cron.
- **Real LLM**: OpenAI-compatible `/chat/completions` streaming (OpenAI / DeepSeek / Qwen / vLLM / Ollama), falls back to local extractive answers without a key; the prompt distinguishes "not mentioned in this round's references" from "not in the knowledge base"; history is only used for coreference; citations are validated and cleaned.

### Model configuration center

- `/admin/model-config` configures **LLM / Embedding / Reranker** online (enable mode, base URL, model, API key, temperature, timeout, context budget, sensitive-data toggle, connection test) — takes effect immediately, no restart.
- Config is persisted Fernet-encrypted in `app_meta.model_config_enc`; APIs only return a `****last4` mask.
- Changing the Embedding config triggers background re-embedding of all chunks and a Milvus index rebuild, with live progress on the page.
- The employee portal header shows a live `LLM mode` / `Local retrieval mode` badge.

### Enterprise-grade & operations

- **RBAC**: `admin` / `member` roles, PBKDF2 password hashing, HMAC token + HttpOnly cookie; KB visibility (`public` / `restricted`) + per-member grants; sessions are strictly private (even admins can only access their own).
- **Classification protection**: L1–L4 data classification; L3/L4 chunks, or KBs with external LLM disabled, block sending raw text to public LLMs.
- **Readiness check**: `/api/admin/readiness` + dashboard health strip (fail / warn / ok + fix hints), collapsed by default so it never pushes core KPIs below the fold.
- **Observability**: query logs / login audit / usage stats (per-day / per-user volume, refusal rate, tokens, cost estimate), CSV export, retention auto-purge, Prometheus `/api/metrics`.
- **Rate limiting & audit**: login lockout on repeated failures, uniform error messages, upload / chat rate limits; shared SQLite counters + scheduler leader election (safe for multi-worker single node).
- **Open API**: `/admin/api-keys` manages API keys (hashed storage, one-time plaintext, scope / KB grants, rate limit, expiry, rotation); `/api/v1/retrieval|chat|kbs|documents` for OA / ticket systems via Bearer; OpenAPI docs at `/docs`.
- **Ops**: server-side pagination and search for documents & sessions, backup / restore scripts, document-hash backfill, log purge, FTS rebuild, read-only load-test script `scripts/loadtest.py`; one-command Docker Compose deployment.

## Screenshots

| Login `/login` | Admin dashboard `/admin/dashboard` |
| :---: | :---: |
| [![Login](docs/screenshots/login.png)](docs/screenshots/login.png) | [![Dashboard](docs/screenshots/dashboard.png)](docs/screenshots/dashboard.png) |

| Knowledge bases & classification `/admin/kbs` | Data source connectors `/admin/sources` |
| :---: | :---: |
| [![Knowledge bases](docs/screenshots/knowledge-bases.png)](docs/screenshots/knowledge-bases.png) | [![Data sources](docs/screenshots/sources.png)](docs/screenshots/sources.png) |

| Query logs & usage `/admin/logs` | Upload ingestion (async jobs) `/admin/upload` |
| :---: | :---: |
| [![Query logs](docs/screenshots/logs.png)](docs/screenshots/logs.png) | [![Upload](docs/screenshots/upload.png)](docs/screenshots/upload.png) |

| Document management `/admin/documents` | Retrieval lab (evidence gate) `/admin/retrieval` |
| :---: | :---: |
| [![Documents](docs/screenshots/documents.png)](docs/screenshots/documents.png) | [![Retrieval lab](docs/screenshots/retrieval.png)](docs/screenshots/retrieval.png) |

## Quick Start

**Requirements**: Node.js 22+, Python 3.12 (or 3.11); macOS provides full Vision OCR, Linux / Docker can use Tesseract / RapidOCR.

```bash
npm run setup     # create backend/.venv, install Python / frontend deps (incl. dev deps)
npm run dev       # dev mode: FastAPI (8787) + Vite (5173, /api proxy)

# or single-port mode (recommended for demos / delivery)
npm run build && npm run start:backend   # only port 8787, UI + API served from the same origin

npm run seed      # optional: inject demo documents and sample sessions (SEED=0 by default, no auto seed)
```

Open <http://localhost:5173>:

1. Unauthenticated visits redirect to `/login`;
2. On first start without `ADMIN_PASSWORD`, a random admin password is printed once in the backend log; you can also set `ADMIN_USERNAME` / `ADMIN_PASSWORD` in `backend/.env` to fix the initial account;
3. With `SEED_DEMO_USERS=1`, a demo member `staff / StaffDemo123!` is created as well;
4. Members land on `/chat`; admins land on the console and can switch via "Admin console ↗" in the header.

<details>
<summary><b>Separate front-end / back-end deployment</b></summary>

```bash
npm run build                                       # frontend/dist
VITE_API_BASE=https://api.example.com npm run build # point to a standalone backend
npm run start:backend                               # uvicorn 0.0.0.0:8787
```

</details>

<details>
<summary><b>Docker Compose (App + standalone Milvus)</b></summary>

```bash
ADMIN_PASSWORD='choose-a-strong-password' docker compose up -d --build
# open http://localhost:8080
```

Includes: multi-stage Nginx frontend + FastAPI backend, plus a standalone Milvus service.

</details>

## Architecture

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

> Layered model: **Document → Section → Chunk → Vector**. Main data (`db.py`) and vector copies (`vector_store.py`) are decoupled, with three backends: Milvus Lite / remote Milvus / SQLite vectors.

## Configuration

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

<details>
<summary><b>4.1 Model configuration in the admin console (recommended, no .env needed)</b></summary>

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

</details>

## Connectors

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

## Tests

- **Backend**: `npm run test:backend` — 144 tests covering review-fix regressions / delivery capabilities / scale / parser fixtures / golden-set eval gate.
- **Frontend**: `npm run test:frontend` — 14 tests (node:test: escaping / rendering / tables / link safety).
- **CI**: `.github/workflows/ci.yml` (pytest + build + frontend tests + docker smoke).
- **Delivery**: see [Engineering review & onboarding guide §13 delivery checklist](docs/engineering-review-and-onboarding.md).

```bash
npm run test:backend    # pytest 144 cases: RBAC / rate limit / lockout, OAuth state, classification history scrub, RAG/FTS5, parsers, golden-set eval
npm run test:frontend   # node:test 14 cases: escaping / rendering / tables / link safety
npm run build           # production frontend build (route-level code splitting)
```

End-to-end manual verification has also been performed: Yuque mock connector incremental sync, Milvus edit / enable-disable / reindex sync, scanned PDF/PNG OCR, DOCX/XLSX/PPTX table parsing, multi-turn memory, SSE stop-generation and interruption persistence, employee portal and admin console, model config save / rebuild / restart recovery.

**Ops scripts**: `scripts/backup.py <dir>` backup / `scripts/restore.py <dir> --force` restore (stop the service first); `scripts/backfill_hashes.py` backfill document hashes; `python -m app.purge_logs --days N` purge logs; `python -m app.rebuild_fts` rebuild the full-text index; `scripts/loadtest.py` read-only load test.

## Project Structure

<details>
<summary>Expand the directory tree</summary>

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

</details>

## Known Limitations

- Yuque / Feishu / Tencent Docs connectors are implemented against the open-platform APIs and covered by mock tests; a real deployment needs apps and authorization configured on each platform.
- Tencent Docs APIs differ across enterprise open-platform versions; the connector adapts via `config.export_url_template`.
- The local hash Embedding is a demo fallback only; production should configure a real Embedding model and Reranker.
- Milvus Lite is suitable for single-node development; production should use a standalone Milvus cluster (see docker-compose).
- Document preview renders parsed text for DOCX / XLSX / PPTX; PDFs and images are embedded directly.

## License

This project is open-sourced under the [MIT License](LICENSE), © 2026 [charl518](https://github.com/char518).

<p align="center">
  <sub>If this project helps you, a Star ⭐ is appreciated · <a href="https://github.com/char518">@charl518</a></sub>
</p>
