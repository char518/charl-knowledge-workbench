# charl 的知识工作台 · 新人研发培训与上手指南

> 适用版本：V3.1（含 Quiet Indigo 设计系统、IM 机器人、动态白标、流式开放 API、多租户 + PostgreSQL/Redis/S3 底座）  
> 面向对象：新加入的后端 / 前端 / 算法 / 实施与运维工程师  
> 目标：**1 天跑通环境与链路，3 天理解核心架构与设计思想，5 天能独立交付新需求**。

---

## 1. 产品定位与整体架构

### 1.1 我们做什么产品

面向企业的 **可观测、可治理、可溯源** 智能知识库平台，同时支持两种交付形态：

1. **轻量单机交付（默认）**：`SQLite (WAL + FTS5) + Milvus Lite + 本地磁盘`，单容器半天完成 POC 上线。
2. **多副本 / 多租户 SaaS 集群**：`PostgreSQL 16 (RLS + tsvector GIN) + Redis + 远程 Milvus (partition_key) + S3/MinIO/OSS`，业务代码通过方言与抽象层保持统一。

### 1.2 系统总架构图

```mermaid
flowchart TB
  subgraph Channels["用户与外部渠道"]
    WebPortal["员工问答门户 /chat\n(Vue 3 + Quiet Indigo)"]
    AdminUI["管理后台 /admin/*\n(知识资产 / 评测 / 运营 / 系统)"]
    IM["飞书 / 钉钉机器人\n(卡片回复 + 赞踩回调)"]
    OpenAPI["开放 API /api/v1/*\n(Bearer rk-… 同步/流式)"]
  end

  subgraph Core["FastAPI 核心服务 (backend/app)"]
    MW["请求中间件\n(X-Request-Id / X-Tenant-Id / CORS / SPA)"]
    Auth["鉴权与 RBAC\n(HttpOnly Cookie / API Key / 密级)"]
    Ingest["文档入库流水线\n(解析 / OCR / 7 种切分 / 向量化)"]
    RAG["混合检索与 Agent\n(BM25 + 向量 + RRF + 精排 + 证据门控)"]
    Research["DeepResearch 状态机\n(Plan → Search → Reflect → Synthesize)"]
  end

  subgraph Data["存储与基础设施（单机 / 集群双模）"]
    DB[("SQLite FTS5\n或 PostgreSQL 16 + RLS")]
    Vec[("Milvus Lite / Standalone\n或 SQLite 向量回退")]
    Cache[("本地/SQLite\n或 Redis 限流/去重/Token")]
    Obj[("本地 uploads\n或 S3 / MinIO / OSS")]
    LLM["OpenAI 兼容 LLM / Embedding / Reranker"]
  end

  Channels --> MW --> Auth
  Auth --> Ingest
  Auth --> RAG
  Auth --> Research
  Ingest --> DB
  Ingest --> Vec
  Ingest --> Obj
  RAG --> DB
  RAG --> Vec
  RAG --> Cache
  RAG --> LLM
  Research --> RAG
```

---

## 2. 核心设计思想（为什么这样写代码）

理解这 **6 条设计原则**，就能看懂仓库里 90% 的代码取舍：

1. **分层知识模型（主数据与索引解耦）**  
   `Document → Section → Chunk → (Vector 副本 + 全文索引副本)`  
   - 编辑单个 Chunk 只重嵌这一块，不动整篇文档；  
   - 切换 Embedding 模型只全量重建向量副本（依据 `embedding_signature`），保留人工修正过的切分边界；  
   - 删除文档按外键级联清理，同时清理 FTS、向量库和源文件。

2. **宁可拒答，不可胡编（证据门控 + 引用校验）**  
   - 检索采用 **向量语义 + jieba BM25 精确词 + RRF 融合 + 可选 Reranker**；  
   - 回答前必须经过 `agent._select_evidence()` 的加权关键词覆盖度与噪声剔除；不足则直接拒答（支持 KB 级自定义兜底话术），不调用 LLM；  
   - LLM 输出后经 `sanitize_citations()` 移除越界引用编号（如只有 5 个来源却编造 `[9]`），前端参考来源区分「已引用 / 未引用」。

3. **合规与密级内建（贴合国内政企）**  
   - 知识库支持 `L1–L4` 数据密级与 `allow_external_llm` 开关；  
   - 当命中 L3/L4 或禁止外发知识库且配置的是公网 LLM 时，**自动阻断向外部发送原文**，降级为本地抽取式回答（DeepResearch 同样生效）；  
   - 会话严格按 `user_id` 隔离（管理员也不能看他人会话）；所有凭证与 API Key 密文/哈希落库。

4. **全链路可观测 + 调优闭环**  
   - 并非“上传→黑盒问答”：入库六阶段进度、Chunk 边界视图与手动拆合、检索三路分数明细、召回测试集命中率、员工 👎 → 管理员纠正 → 一键沉淀为 QA 知识回流知识库，形成完整数据飞轮。

5. **渐进式降级（零 Key 也能完整演示与回归）**  
   - 无 LLM Key → 本地抽取式回答；  
   - 无真实 Embedding Key → 本地 hash 向量；  
   - 无 Milvus → 自动回退 SQLite 向量；  
   - 无 Redis/S3/PG → 默认自动走本地 SQLite 与磁盘。  
   *注意：生产交付前必须清零 `/api/admin/readiness` 体检中的所有 `fail` 项。*

6. **双模演进与租户纵深防御**  
   - SQL 方言通过 `db_dialect.py` 封装，保持单机版与 PostgreSQL 共享业务代码；  
   - 租户上下文通过 `tenant.py`（`ContextVar`）传递，PG 事务内通过 `set_config('app.current_tenant_id', ..., true)` 启用 **RLS 强制隔离**，凭证使用 `crypto.encrypt_for_tenant` 按租户 HKDF 派生子密钥。

---

## 3. 代码目录导航

### 3.1 后端（`backend/app/`）

| 文件 / 目录 | 核心职责 | 新人必读程度 |
| --- | --- | --- |
| `main.py` | FastAPI 装配、生命周期（模型恢复/向量自检/调度器）、租户与 `X-Request-Id` 中间件、SPA 托管 | ★★★ |
| `config.py` | 环境变量加载（先 `.env` 再解析路径），统一配置入口 | ★★★ |
| `db.py` / `db_pg.py` / `db_dialect.py` | SQLite 主库与迁移、PG 连接池 + RLS 封装、跨方言 SQL helper | ★★★ |
| `tenant.py` | `ContextVar` 多租户请求上下文（`tenant_scope` / `system_scope`） | ★★ |
| `storage.py` / `redis_store.py` | 对象存储（本地 / S3）与可选 Redis（限流/去重/Token 缓存） | ★★ |
| `auth.py` / `ratelimit.py` | PBKDF2 密码、HMAC 会话令牌、API Key 鉴权、KB 授权、限流与登录锁定 | ★★★ |
| `ingest.py` / `text.py` | 多格式解析、OCR 路由、7 种切分（含 QA/父子/表格保护）、双索引写入 | ★★★ |
| `vector_store.py` / `embeddings.py` | Milvus / SQLite 向量读写与 Embedding 重试降级 | ★★ |
| `retrieval.py` | 混合检索（向量 + FTS5/BM25 + RRF + Reranker + 标签过滤 + per-KB 配置） | ★★★ |
| `agent.py` / `llm.py` / `research.py` | LangGraph 四节点问答、Prompt 与流式输出、引用清洗、DeepResearch 多轮循环 | ★★★ |
| `model_config.py` | 在线模型配置中心、加密持久化与 Embedding 后台重建状态机 | ★★ |
| `connectors/` | 语雀 / 飞书 / 腾讯文档同步连接器、`sync_engine`、Fernet/HKDF 加密 | ★★ |
| `im/adapters.py` + `routers/im_bots.py` | 飞书加密事件/卡片回复/赞踩回调、钉钉 HMAC 签名/Markdown 回复、模拟器 | ★★ |
| `routers/` | REST & SSE 路由层（`auth`/`kbs`/`documents`/`chunks`/`chat`/`open_api`/`recall`/`misc` 等） | ★★ |

### 3.2 前端（`frontend/src/`）

| 文件 / 目录 | 核心职责 |
| --- | --- |
| `lib/brand.js` | 动态白标品牌 store（启动拉取 `/api/branding`，按主色自动派生全套 CSS 令牌） |
| `lib/api.js` | 统一 HTTP/SSE 客户端（内存 token + HttpOnly Cookie、`streamChat`/`streamResearch`/`streamRegenerate`） |
| `lib/format.js` | 时间/字节格式化与**先转义防 XSS** 的 Markdown 渲染（代码复制、引用角标、表格预览） |
| `styles/` | **Quiet Indigo** 设计系统（令牌统一在 `base.css`，改色只改变量，严禁硬编码旧蓝） |
| `layouts/` | `PortalLayout.vue`（员工问答门户顶栏） / `AdminLayout.vue`（管理后台侧栏布局） |
| `components/` | `AppSidebar`（分组导航）、`CommandPalette`（⌘K）、`Modal`（内部滚动）、`MarkdownView`、`ResearchTrail`、`Icon` |
| `views/EmployeeChat.vue` | 员工问答主界面（按需展开来源抽屉、引用悬浮预览、流式重新生成、多库+标签筛选、深度研究） |
| `views/Dashboard.vue` | 运营驾驶舱（紧凑就绪体检条 + 4 大待办 KPI + 链路状态与 7 日趋势） |
| `views/admin/` | `KnowledgeBases`、`DataSources`、`RecallTests`、`Logs`（日志/事件/审计/用量）、`ApiKeys`、`ImBots`、`Branding`、`ModelConfig`、`Users` |

---

## 4. 两条核心链路时序图

### 4.1 员工问答 SSE 链路（`/api/chat`）

```mermaid
sequenceDiagram
  actor U as 员工 (EmployeeChat.vue)
  participant API as routers/chat.py
  participant A as agent.py
  participant R as retrieval.py
  participant L as llm.py

  U->>API: POST /api/chat (kbIds, tags, useMemory)
  API->>A: prepare_answer()
  A->>R: search(混合召回 + 标签下推 + per-KB 配置)
  R-->>A: hits (含三路分数与高亮词)
  A->>A: _select_evidence() 证据门控 & 密级检查
  API-->>U: SSE session → trace* → sources
  alt 允许外部 LLM 且证据充足
    API->>L: stream_answer(messages)
    L-->>API: token 流
    API-->>U: SSE delta*
    API->>API: sanitize_citations() + suggest_followups()
  else 证据不足 / 机密阻断 / QA 直返
    API-->>U: SSE delta (兜底/抽取/QA标准答案)
  end
  API->>API: persist_turn() 写 messages + query_logs
  API-->>U: SSE done (含 cleaned answer / citedNumbers)
```

### 4.2 飞书 / 钉钉机器人链路

```mermaid
sequenceDiagram
  actor E as 群成员
  participant IM as 飞书 / 钉钉平台
  participant W as routers/im_bots.py
  participant D as Redis / DB 去重
  participant RAG as _run_rag_answer()

  E->>IM: @机器人 差旅标准是多少？
  IM->>W: POST /api/im/{provider}/{bot_id}/webhook
  W->>W: 验签 / AES解密 / Token校验
  W->>D: claim_dedup(event_id)
  alt 飞书
    W-->>IM: 立即返回 200 accepted (防 3s 重试)
    W->>RAG: 后台检索与生成
    RAG-->>W: answer + sources + logId
    W->>IM: reply Interactive Card (附 👍/👎)
    E->>IM: 点击 👎 需改进
    IM->>W: card.action.trigger (logId, rating=-1)
    W->>W: 回写 query_logs.feedback = -1
  else 钉钉
    W->>RAG: 检索与生成
    W-->>IM: 返回 Markdown + 异步 POST sessionWebhook
  end
```

---

## 5. 本地快速上手

### 5.1 环境与启动

- 要求：**Python 3.11 / 3.12**、**Node.js 22+**。

```bash
# 1. 初始化前后端依赖
npm run setup

# 2. 开发模式（热更新）：后端 8787 + Vite 5173
npm run dev

# 或者单容器/单端口模式（推荐演示与快速自测）
npm run build && npm run start:backend
# 打开 http://localhost:8787

# 3. 可选：注入演示数据与演示员工账号（生产务必保持 SEED=0）
npm run seed
```

- 首次启动未设 `ADMIN_PASSWORD` 时，随机管理员密码会打印在后端启动日志中。
- 登录后建议第一时间前往 **`/admin/model-config`** 配置真实 LLM 与 Embedding（保存后自动触发向量重建），以及 **`/admin/branding`** 体验动态白标。

### 5.2 日常验证命令

```bash
npm run test:backend     # pytest 全量后端测试（当前 134 条）
npm run test:frontend    # node:test 前端渲染与状态机测试（当前 14 条）
npm run build            # Vite 生产构建
# 盘点 SQLite → PostgreSQL 迁移行数（不连接 PG）
backend/.venv/bin/python scripts/migrate_sqlite_to_pg.py --sqlite backend/data/rag.db --dry-run
```

---

## 6. 新人 5 天上手实战路线

| 天数 | 学习目标 | 必读文件 | 动手小任务（验收标准） |
| --- | --- | --- | --- |
| **Day 1** | 跑通全流程 | `README.md`、本指南 §1–§5 | 本地启动 → 上传 1 份含表格 PDF → 在 `/chat` 提问并点开 `[1]` 引用预览 → 在 `/admin/retrieval` 对比三路分数 |
| **Day 2** | 理解入库与切分 | `ingest.py`、`text.py`、`chunks.py` | 试用 `qa` 与 `parent_child` 策略，并在 Chunk「边界视图」做一次拆分/合并；阅读 `tests/test_chunk_intervention.py` |
| **Day 3** | 理解检索与 Agent | `retrieval.py`、`agent.py`、`llm.py`、`research.py` | 用 `/admin/recall-tests` 建 3 条测试问题并调参对比命中率；追踪一次 SSE `chat` 的 `sources→delta→done` |
| **Day 4** | 理解前端设计与开放集成 | `styles/base.css`、`EmployeeChat.vue`、`open_api.py`、`im_bots.py` | 在 `/admin/api-keys` 建 Key 并 curl 调通 `/api/v1/chat/stream`；在 `/admin/im-bots` 创建模拟机器人并预览卡片报文 |
| **Day 5** | 掌握工程规范与扩展 | `db_dialect.py`、`tenant.py`、`001_init_multi_tenant.sql` | 提一个小型 PR（如新增一个测试或管理页筛选），**同时通过 `npm run test:backend`、`npm run test:frontend`、`npm run build`** |

---

## 7. 常见扩展开发规范（避坑清单）

1. **新增后端 API 与 SQL**
   - 严禁把用户输入拼接进 SQL；占位符统一用 `?`，日期截取和 JSON 数值提取用 `db_dialect.day_expr` / `db_dialect.json_int_expr`，Upsert 用 `INSERT ... ON CONFLICT (...)`；
   - 新增租户业务表必须在 `backend/sql/postgres/001_init_multi_tenant.sql` 同步补 `tenant_id` 与 RLS 策略；
   - 管理员接口必须加 `Depends(auth.require_admin)`，普通用户资源必须校验 `kb` 授权与 `session.user_id == user["id"]`；
   - 敏感操作（建 Key、改模型、改品牌、接机器人、删成员）写入 `auth_audit`。

2. **新增前端页面与样式**
   - 颜色/圆角/阴影**只使用 `styles/base.css` 变量**（如 `var(--blue)`、`var(--line)`、`var(--ink)`），不要硬编码色值（确保动态白标主题一键换肤生效）；
   - 长表单弹窗统一复用 `<Modal>`（已内置内部滚动与固定底栏），禁止使用原生 `window.confirm`（同步路由守卫除外）；
   - 涉及 HTML 渲染（`v-html`）必须遵循 **`escapeHtml` 先转义再替换**，严禁把后端原文或 LLM 输出直接喂给 `v-html`；
   - 新增管理页需同步登记 `router.js`、`AppSidebar.vue`（放到对应分组）和 `CommandPalette.vue`。

3. **新增 IM 渠道（如企微）**
   - 在 `backend/app/im/adapters.py` 增加验签、解密、消息提取与卡片构造纯函数；
   - 在 `backend/app/routers/im_bots.py` 注册 `/api/im/<provider>/{bot_id}/webhook`，复用 `_dedup_claim`（Redis 优先）与 `_run_rag_answer`；
   - 在 `ImBots.vue` 的 `PROVIDERS` 映射里加一条表单定义即可复用全套管理 UI。

4. **新增切分策略**
   - 在 `ingest.py` 的 `ALLOWED_STRATEGIES` 与 `split_chunks` 增加分支；
   - 若该策略需要原子保护（如表格/QA），设 `protected=1` 并在 `chunks.py` 的干预校验里排除拆合；
   - 补充 `backend/tests/` 单测并更新前端策略下拉项。

---

## 8. 生产部署与 SaaS 演进 Checklist

| 部署形态 | 数据库 | 缓存/队列 | 向量库 | 文件存储 | 关键环境变量 |
| --- | --- | --- | --- | --- | --- |
| **POC / 单机团队（≤50 人）** | SQLite WAL | SQLite（默认） | Milvus Lite | 本地磁盘 | `SEED=0`, `AUTH_SECRET`, `APP_SECRET_KEY` |
| **单机多 Worker（推荐中小客户）** | SQLite WAL | SQLite / Redis | **远程 Milvus** | 本地 / S3 | `MILVUS_URI=http://...`, `COOKIE_SECURE=1` |
| **多副本 / 多租户 SaaS 集群** | **PostgreSQL 16 + RLS** | **Redis 7** | **Milvus 集群** | **S3 / MinIO / OSS** | `DATABASE_URL=postgresql://...`, `REDIS_URL=redis://...`, `RATELIMIT_BACKEND=redis`, `STORAGE_BACKEND=s3` |

* 交付前必看 `/api/admin/readiness`（看板顶部体检条）：`LLM 未启用`、`Embedding 仍为 hash`、`CORS 为 *`、`FTS 不可用` 为 **fail 红线**，必须清零。
* 存量 SQLite 上云迁移顺序：执行 `001_init_multi_tenant.sql` → 安装 `backend/requirements-saas.txt` → 跑 `scripts/migrate_sqlite_to_pg.py --dry-run` → 正式迁移并核对行数 → 跑黄金集评测确认召回率无回退。

---

## 9. 高频故障排查 FAQ

1. **`vite build` 或 `npm run dev` 启动后立刻退出？**  
   Vite 在 `CI !== "true"` 时 stdin 结束会自动退出；仓库的 `scripts/dev.mjs` 已对前端子进程固化 `CI=true`。如仅需演示或联调，推荐 `npm run build && npm run start:backend` 单端口同源访问（8787）。
2. **上传文档或重索引报错，或者 Milvus 报 `LOCK` 占用？**  
   Milvus Lite 为单进程文件锁模型，切勿在后端运行时另起进程直连同一个 `milvus.db`，多 worker 必须改用远程 Milvus。
3. **改了 Embedding 模型后检索没结果？**  
   模型保存会触发后台重嵌并重建索引，请等待 `/admin/model-config` 进度条到 100%；若中途重启，服务启动时 `ensure_embedding_consistency()` 会自动接续修复。
4. **飞书机器人收不到消息或重复回复？**  
   - 检查回调 URL 是否公网 HTTPS 且包含正确 `bot_id`；  
   - 确认飞书开放平台已订阅 `im.message.receive_v1` 并开通回复权限；  
   - 重复回复先检查 `im_event_dedup` 表或 Redis `rag:dedup:*` 键是否正常写入。
5. **切换主题色后个别按钮颜色没变？**  
   全局检查 CSS 中是否出现硬编码色值，统一替换为 `var(--blue)` / `var(--blue-soft)` / `var(--blue-border)` / `var(--blue-ink)`。
