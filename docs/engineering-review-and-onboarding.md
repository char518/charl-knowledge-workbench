# charl 的知识工作台 · 工程评审与新人上手指南

> 版本：v1.0（2026-12-16）
> 适用代码基线：V3（FastAPI + LangGraph + Milvus + Vue3，含 RBAC / 模型配置中心 / 在线文档连接器）
> 读者：新加入的后端 / 前端 / 算法工程师、负责部署与运维的同学、需要做技术评审的同学
> 配套文档：[README.md](../README.md)（快速开始与功能清单）、本文（原理深挖 + 工程评审 + 学习路径）

---

## 0. 怎么读这份文档

| 你的目标 | 建议阅读顺序 |
| --- | --- |
| 第一天把项目跑起来 | §5 运行手册 → §1.3 目录结构 → §10 FAQ |
| 理解“一条问答是怎么产生的” | §2 数据模型 → §3 端到端链路 → §9.2 代码阅读顺序 |
| 接手某个模块做需求 | §3 对应小节 → §6 API 一览 → §7 评审清单中该模块的条目 |
| 做技术评审 / 排期优化 | §7 评审清单 → §8 路线图 → 附录 A 评测基线 |
| 准备上线 / 运维 | §5.5 Docker → §7 中 P0/P1 安全与运维条目 → §10 FAQ |

阅读约定：

- 代码定位统一写成 `backend/app/xxx.py :: function_name` 的形式，函数名比行号稳定，行号会随迭代漂移。
- “已验证”表示本文作者在当前基线上实际运行 / 阅读确认过；“建议”表示尚未实现的改进方案。
- 评审条目编号 `R-xx` 全文唯一，排期与 PR 描述中请直接引用编号。

---

## 1. 项目概览

### 1.1 它在解决什么问题

企业知识问答的难点通常不在“模型会不会说话”，而在：

1. **来源杂**：PDF / Word / Excel / PPT / Markdown / 扫描件 / 在线文档混在一起；
2. **结构丢**：表格、图片、字段名被切碎后无法参与检索与回答；
3. **命中不稳**：纯向量检索对“标题词 / 课程名 / 字段名”这类精确词不敏感；
4. **不可核查**：回答没有来源，出错无法定位；
5. **链路割裂**：入库、检索、问答、运维各自为政，缺少观测与调试面。

本项目把上述环节串成一条**可观测、可运维、可溯源**的流水线，并提供两个门户：

- `/chat`：员工问答门户（知识库切换、流式回答、参考来源、原文预览、赞踩反馈、会话管理）；
- `/admin/*`：管理后台（总览、知识库、数据源、上传、文档、Chunk、检索调试、问答日志、成员、模型配置）。

**能力边界（先说清楚，避免误用）**：

- 单组织、单机优先的部署形态；隔离粒度是“知识库 + 成员授权”，不是多租户 SaaS；
- 默认 Embedding 为**本地哈希向量**（词面匹配，无语义），语义能力需要外接真实 Embedding 模型；
- 默认 LLM 未配置时走**本地抽取式回答**（规则拼接 + 引用），不是大模型生成；
- OCR 依赖平台：macOS Vision（需编译二进制）/ Linux tesseract / 可选 RapidOCR；
- 任务队列与调度器是**进程内**实现；重启会把遗留任务标记为 `interrupted` 并提供重试入口（R-06 已修复），但不会自动续跑上传类任务。

### 1.2 技术栈总览

| 层 | 选型 | 版本（requirements / package.json） | 说明 |
| --- | --- | --- | --- |
| 后端框架 | FastAPI + Uvicorn | 0.168.1 / 0.57.0 | 同步路由 + `run_in_threadpool`，SSE 用 `StreamingResponse` |
| Agent 编排 | LangGraph | 1.3.3 | `understand → retrieve → prefetch → compose`；不可用时回退顺序执行 |
| 向量库 | Milvus（pymilvus 3.0.4 / milvus-lite 3.2.2） | — | 本地 Lite 文件或远程 standalone；失败回退 SQLite 向量 |
| 主数据库 | SQLite（WAL） | 标准库 | 文档 / 切分 / 会话 / 日志 / 权限 / 任务 / 元数据 |
| 全文检索 | SQLite FTS5 + jieba | 0.42.1 | BM25 打分，`bm25(chunks_fts)` |
| 文档解析 | PyMuPDF / python-docx / openpyxl / python-pptx / BeautifulSoup | 见 requirements | 原生解析链路 |
| OCR | macOS Vision 二进制 / tesseract / RapidOCR（可选） | — | `backend/tools/ocr.m` 为 Objective-C 源码 |
| LLM / Embedding / Reranker | OpenAI 兼容 HTTP（httpx 0.29.0） | — | 流式 chat、embeddings、rerank |
| 加密 | cryptography（Fernet + HKDF）、PBKDF2、HMAC | 51.0.1 | 凭证加密、密码哈希、会话令牌 |
| 前端 | Vue 3.5 + Vue Router 4 + Vite 5 | 见 frontend/package.json | 纯 JS（无 TS）、单文件组件、全局 CSS |
| 测试 | pytest + respx | 9.2.0 / 0.23.1 | 23 个后端用例；前端暂无自动化测试 |
| 部署 | Docker 多阶段（node 构建 → python + nginx） | — | 单容器内 nginx + uvicorn；compose 附带 Milvus standalone |

### 1.3 目录结构（带职责注释）

```text
ragagent/
├── backend/
│   ├── app/
│   │   ├── main.py            # FastAPI 装配、lifespan（启动自检/重建/种子/调度器）、全局异常处理
│   │   ├── config.py          # 环境变量 → 模块级配置（注意 R-05 的加载顺序问题）
│   │   ├── db.py              # SQLite 连接（thread-local）、建表/加列迁移、FTS5 维护、app_meta
│   │   ├── auth.py            # PBKDF2 密码、HMAC 令牌、Cookie/Bearer 解析、RBAC 与知识库授权
│   │   ├── ingest.py          # 解析双链路、OCR 路由、Section/Chunk 切分、双索引写入、删除/重建
│   │   ├── text.py            # 归一化、分词（jieba+二元组）、token 估算、关键词、表格抽取、哈希向量
│   │   ├── embeddings.py      # Embedding Provider（openai/hash）、重试与降级、签名与维度
│   │   ├── vector_store.py    # Milvus / SQLite 两种向量存储实现与工厂
│   │   ├── retrieval.py       # BM25(FTS5) + 向量 + RRF 融合 + 可选 Reranker
│   │   ├── agent.py           # LangGraph 节点、证据筛选、抽取式回答、Prompt 组装入口、落库
│   │   ├── llm.py             # 系统提示词、上下文预算、流式 chat 客户端
│   │   ├── model_config.py    # 模型配置持久化/生效/连接测试/向量重建状态机
│   │   ├── jobs.py            # 进程内任务队列 + SSE 进度 + 定时同步调度器
│   │   ├── services.py        # 统计聚合、会话装载、SSE 帧封装
│   │   ├── seed.py            # 演示数据种子（文档 + 示例会话）
│   │   ├── refresh_demo.py    # 仅刷新演示文档/会话的开发工具
│   │   ├── routers/           # auth/users/kbs/sources/jobs/documents/chunks/misc/model_config/chat
│   │   └── connectors/        # yuque/feishu/tencent_docs + sync_engine + crypto + url_parser
│   ├── tests/                 # conftest（临时 DATA_DIR）+ test_v3 / test_model_config / test_retrieval_quality
│   ├── tools/                 # ocr.m / make-artifacts.m（macOS）与编译产物 bin/
│   ├── samples/               # 生成的演示 PDF / 扫描件 PNG
│   ├── data/                  # 运行时：rag.db / milvus.db / uploads/（已 gitignore）
│   ├── requirements.txt       #  pinned 依赖（含测试依赖，见 R-40）
│   └── .env.example
├── frontend/
│   ├── src/
│   │   ├── router.js          # 路由表 + 登录/管理员守卫
│   │   ├── store.js           # 全局 reactive store（stats/services/toasts）+ 旧路由兼容
│   │   ├── lib/               # api.js（fetch+SSE）、auth.js、nav.js、format.js（渲染/转义）
│   │   ├── layouts/           # PortalLayout（员工）/ AdminLayout（管理）
│   │   ├── views/             # 员工问答 + 管理各页；Chat.vue 为死代码（R-33）
│   │   ├── components/        # Icon/Modal/MarkdownView/PageHeader/ToastHost/AppSidebar
│   │   └── styles.css         # 全局样式与设计变量（1262 行单体，R-41）
│   └── vite.config.js         # dev/preview 代理 /api → 127.0.0.1:8787
├── docker/                    # entrypoint.sh（nginx+uvicorn）、nginx.conf
├── scripts/                   # setup.sh、dev.mjs（并行起前后端）
├── docs/                      # screenshots/ + 本文
├── Dockerfile / docker-compose.yml
└── package.json               # 根脚本：setup/dev/build/test:backend/seed…
```

### 1.4 运行形态

| 形态 | 命令 | 拓扑 | 适用 |
| --- | --- | --- | --- |
| 本地开发 | `npm run setup && npm run dev` | Vite(5173) 代理 → uvicorn(8787, --reload) → Milvus Lite 文件 | 日常开发 |
| 前后端分离部署 | 后端 `npm run start:backend`；前端 `npm run build` 后静态托管，`VITE_API_BASE` 指向后端 | 静态站 + API | 已有网关/静态托管 |
| 单容器 | `docker compose up --build` | nginx(80) → uvicorn(8787)；Milvus standalone(19530) | 演示/小规模生产 |

> 注意：Milvus Lite 是**单进程文件锁**模型。同一 `milvus.db` 不能被两个进程同时打开（开发时 `--reload` 只有一个 worker 所以没问题；不要加 `--workers N`，也不要在跑着服务时另起脚本直连同一个 Lite 文件）。需要多进程/多副本时改用远程 Milvus（`MILVUS_URI=http://host:19530`）。详见 R-10。

---

## 2. 核心概念与数据模型

### 2.1 分层知识模型

```text
Document（文档主数据：名称/大小/状态/解析模式/策略/来源/哈希）
   └── Section（章节：标题/层级/路径/页）
         └── Chunk（切分块：内容/类型/protected/tokens/offset/page/enabled/keywords）
               ├── Vector 副本（chunks.vector BLOB + Milvus collection 行）
               └── FTS 副本（chunks_fts.tokens_text，jieba+二元组分词）
```

设计意图：**主数据、切分块、向量副本解耦**。

- 编辑 Chunk 只重算该块向量与 FTS 行，不动文档；
- 换 Embedding 模型只重建向量副本（`embedding_signature` 记录签名），文档与切分不变；
- 删除文档级联删除 Section/Chunk（外键 `ON DELETE CASCADE`），并手动清理 FTS 行、Milvus 行、源文件。

### 2.2 表清单与职责

| 表 | 职责 | 关键点 |
| --- | --- | --- |
| `documents` | 文档主数据 | `status`(processing/ready/failed)、`parse_mode`(native/ocr)、`content_hash`+`external_version` 用于增量同步 |
| `sections` | 章节树 | `path` 为 “ / ” 连接的面包屑 |
| `chunks` | 切分块 | `protected=1` 表示表格/代码保护块；`vector` 为 float32 小端 BLOB；`vector_id` 为死字段（R-35） |
| `chunks_fts` | FTS5 虚表 | `chunk_id/doc_id/kb_id` UNINDEXED，`tokens_text` 参与匹配；无触发器，靠代码维护（R-18） |
| `sessions` / `messages` | 会话与消息 | `messages.meta` JSON 存 sources/trace/usage/confidence/latencyMs/citedNumbers 等 |
| `query_logs` | 问答观测 | latency_ms（含生成）、top_score、source_count、insufficient、feedback |
| `message_feedback` | 赞踩 | `UNIQUE(message_id, user_id)` |
| `users` / `kb_permissions` | 账号与知识库授权 | 角色 admin/member；permission 目前仅 read 生效（manage 未实现，R-14） |
| `knowledge_bases` | 知识库 | visibility(public/restricted)、classification(L1–L4)、allow_external_llm、default_strategy、sample_questions |
| `data_sources` | 在线文档源 | credentials_enc（Fernet）、config_json、sync_cron、next_sync_at |
| `ingest_jobs` / `ingest_events` | 任务与入库事件 | 任务状态 queued/running/succeeded/failed；事件按 stage 记录耗时 |
| `app_meta` | 元数据 KV | `auth_secret`、`app_secret_key`、`embedding_signature`、`model_config_enc`、`model_config_updated_at`、`schema_version` |

### 2.3 关键 JSON 结构

`messages.meta`（回答落库）：

```jsonc
{
  "sources": [           // 注入给模型/展示的证据片段（编号 n 从 1 开始）
    {
      "n": 1, "chunkId": "chk_…", "docId": "doc_…", "docName": "…", "kbId": "kb_…",
      "page": 1, "section": "四、住宿标准", "type": "table", "protected": true,
      "snippet": "…原文…",
      "scores": { "final": 0.03, "finalNorm": 1.0, "vector": 0.12, "bm25": 7.25, "rrf": 0.03 },
      "ranks": { "vector": 37, "bm25": 9 },
      "classification": "L2", "allowExternalLlm": true, "sourceUrl": ""
    }
  ],
  "trace": [ { "kind": "stage|tool", "id": "understand", "label": "理解问题", "ms": 1, "detail": "…" } ],
  "usage": { "promptTokens": 1177, "completionTokens": 406, "totalTokens": 1583 },
  "confidence": 0.83,          // LLM 模式=证据覆盖度推导；抽取模式=规则置信度
  "latencyMs": 1520,           // 含生成的总耗时
  "retrievalMs": 30,           // 检索+预取耗时
  "generator": "llm",          // llm | extractive
  "model": "deepseek-flash",
  "citedNumbers": [1, 2],      // 回答中实际引用且合法的编号
  "rewrittenQuery": "…", "intent": { "id": "price", "label": "价格 / 费用" }
}
```

### 2.4 ID 与时间约定

- ID：`db.uid(prefix)` → `prefix_<uuid4hex>`，如 `doc_`、`chk_`、`ses_`、`msg_`、`job_`、`usr_`、`kb_`（默认库固定 `kb_default`）。
- 时间：UTC ISO8601 毫秒 + `Z`（`db.now_iso()`）；调度器用秒级。前端 `fmtTime` 做“刚刚/N 分钟前/昨天”等智能展示。
- 向量 BLOB：`struct.pack('<%df' % dim, *vec)`，读取 `blob_to_vector`；维度 = `len(blob)//4`。

---

## 3. 端到端链路详解

### 3.1 入库流水线（`ingest.py :: ingest_buffer`）

阶段与进度（前端 `Upload.vue` 的六步卡片与之对应）：

| 阶段 | 进度 | 动作 | 事件/观测 |
| --- | --- | --- | --- |
| save | 10 | 扩展名白名单校验 → 路径穿越校验 → 落盘 `data/uploads/<doc_id>.<ext>` → 登记/更新 documents(status=processing) | `ingest_events(save)` |
| parse | 32 | `parse_file` 按扩展名分派；PDF 逐页判断是否 OCR；输出 text/pages/tables/images/mode | `ingest_events(parse)`，meta.routeReason |
| chunk | 55 | `parse_markdown_blocks`/`parse_plain_blocks` → `build_sections` → `split_chunks(strategy)` | `ingest_events(chunk)` |
| embed | 80 | `provider.embed_batch(all chunk contents)` 一次性向量化 | 失败则整篇 failed（保留旧块） |
| index | 92 | 事务内：删旧 FTS 行/Chunks/Sections → 插新 → 更新 documents 统计与 meta | FTS 失败仅置 `fts_ok=False`（R-18） |
| ready | 100 | `vector_store.rebuild_doc(doc_id)` 同步 Milvus；返回序列化文档 | `ingest_events(ready)` |

失败语义：

- 重索引失败且原本有块 → 保留旧块，`status='ready'` 但 `error` 字段有值（**状态与 error 并存容易误读**，建议引入 `stale` 标记）；
- 首次入库失败 → `status='failed'`，`ingest_events(error)`。

并发模型：`INGEST_LOCK` 仅保护工具编译等全局动作；入库按 **doc_id 粒度加锁**（`_doc_lock`），不同文档可并行（R-15 已修复）。同文档重索引/编辑仍串行以防竞态。

### 3.2 解析双链路与 OCR 路由

- 原生链路：PyMuPDF（PDF 文本层+表格）、python-docx（含 XML 回退）、openpyxl、python-pptx、BeautifulSoup（HTML，先剥 script/style）、编码嗅探（utf-8-sig/utf-8/gb18030/big5）。
- OCR 链路：`ocr_image_file` 依次尝试 Vision 二进制 → RapidOCR → tesseract（`OCR_ENGINE` 可强制）。
- 路由启发式（`ingest.py :: score_route` + `parse_pdf` 逐页判断）：
  - 图片类 → 直接 OCR；
  - PDF 单页原生非空白字符 `< 60` → 该页渲染 170dpi PNG 走 OCR，OCR 结果更长才替换；
  - 表格数 ≥ 2 → 切分策略 auto 落为 `table`，否则 `structure`；
  - 路由理由写入 `documents.meta.routeReason`，前端上传页/文档页可见。

平台矩阵（已验证）：

| 平台 | Vision 二进制 | tesseract | RapidOCR |
| --- | --- | --- | --- |
| macOS（普通终端） | 可用（需 `clang` 编译 `tools/ocr.m`，`OCR_AUTO_BUILD=1` 或手工编译） | 需自装 | 需 pip 可选包 |
| macOS（受限沙箱） | 常失败（Vision 需用户会话） | 同上 | 同上 |
| Linux / Docker | 不可用 | 镜像已装 eng+chi_sim | 可选安装 |

> 新人提示：仓库里的 `tools/bin/ocr` 是 **macOS 编译产物**且被 gitignore；新克隆的 Linux 环境不会拥有它，属正常现象，走 tesseract 即可。

### 3.3 切分策略与保护式切分（`ingest.py :: chunk_section / split_large_table`）

| 策略 | 块上限(字符) | 重叠 | 特点 |
| --- | --- | --- | --- |
| structure | 520 | 60 | 按章节/段落聚合，默认 |
| semantic | 400 | 0 | 相邻块余弦 < 0.16 才切（hash 向量下近似词面） |
| sliding | 460 | 90 | 固定窗口+重叠 |
| table | 520 | 60 | 表格优先独立成块 |
| auto | — | — | 表格≥2 → table，否则 structure |

保护式切分要点：

- 表格块（Markdown 管道表或 OCR `<table>`）**独立成块且 `protected=1`**，不做重叠拼接；
- 超大表按行切（`split_large_table(max_tokens=800)`），每片保留表头；
- 代码块独立成块（三反引号围栏包裹）；
- 超长段落按句子边界（。！？；换行）二次切；
- 过滤非空白字符 < 8 的碎块。

已知取舍：块上限按**字符**而非 token；`count_tokens` 是估算（汉字×0.9 + 拉丁词×0.4），与真实 tokenizer 有偏差（R-27）。

### 3.4 双索引写入与一致性

- 向量：`chunks.vector`（权威副本）+ Milvus 行（检索副本）。Milvus schema：`id/doc_id/kb_id/enabled/vector`，COSINE + AUTOINDEX；维度或 kb 字段变化时**drop 重建**再从 DB 全量灌入。
- 全文：`chunks_fts` 行与 chunk 一一对应；写入/编辑/删除都在代码里手动维护；FTS 写入失败会记日志并写 `app_meta.fts_last_error`（不再静默）；启动时 `ensure_fts` 用计数判断是否全量重建；运维可用 `POST /api/admin/rebuild-fts` 或 `python -m app.rebuild_fts` 强制重建（R-18 已修复）。
- 启动自检（`main.py :: ensure_embedding_consistency`）：比较 `app_meta.embedding_signature` 与当前 provider 签名、向量字节长度集合；不一致则全量重算（`model_config.reembed_all_chunks`），随后 `rebuild_all/ensure_synced`。

### 3.5 混合检索（`retrieval.py :: search`）

1. `load_chunks(doc_ids, kb_ids)`：**一次性把过滤后的全部 chunk（含 content 与 vector）读进内存**（R-07，可扩展性瓶颈）。
2. 向量召回：`provider.embed(query)` → `store.search(limit=max(50, top_k*5))`；失败置 `vectorDegraded` 并跳过。
3. BM25：`bm25_scores_fts` 用 `query_fts_terms(query)`（jieba 词 + 二元组，**已过滤停用词/单字/1–2 位纯数字**）构造 `OR` MATCH，`bm25(chunks_fts)` 取负转分数；FTS 不可用回退 Python BM25。
4. RRF 融合：`rrf = 1/(60+vectorRank) + 1/(60+bm25Rank)`（缺一路则该项 0），按 rrf 排序取 `top_k`。
5. 归一化：`finalNorm = final/max(final)`，`vectorNorm/bm25Norm` 同理，供 UI 与证据筛选使用。
6. 可选 Reranker：`maybe_rerank` 对前 `RERANK_TOP_N` 候选调用 `/rerank`（openai_compatible/jina），成功则用 rerank 分重排。

> 为什么标题词/字段名能命中：BM25 路负责精确词；为什么语义问法能命中：向量路负责语义。**hash 向量只有词面能力**，所以“深圳 ↔ 广深/一线城市”这类桥接必须靠真实 Embedding（附录 B）。

### 3.6 证据筛选与充分性判定（`agent.py :: _select_evidence`）

输入：检索 hits（候选数 = `min(40, max(topK*3, 24))`）、问题、意图。步骤：

1. 词面项 `raw_terms`：`tokenize(question)` 中长度>1、非泛词、非 1–2 位纯数字；
2. 关键词 `key_terms`：`word_terms(question)`（jieba 词+拉丁词，去停用/单字/短数字）再去 `GENERIC_TERMS`；
3. 匹配 haystack = **content + section + sectionPath + docName**（章节/文档名参与匹配是关键改进）；
4. IDF 加权覆盖：`keyCoverage = Σidf(命中关键词)/Σidf(全部关键词)`，idf 在候选集内统计；
5. `noiseOnly`：有关键词但一个都没命中且向量分 < 0.32（非 hash 模式）→ 降权×0.35 且**禁止入选**；
6. 排序分：`finalNorm×(0.55+min(1, keyCoverage×1.5+coverage×0.6)) + intent_affinity + min(0.25, 命中数×0.05)`；
7. 充分性：非 hash 模式允许 `top_vec≥0.25 / top_bm25≥1.5` 兜底；hash 模式要求命中关键词数 ≥（关键词≤2 ? 1 : 2）且 `top_keyCoverage≥0.25 或 top_bm25≥1.2`；不满足 → **拒答**（不进入 LLM）；
8. 选取：跳过 noiseOnly；后续块要求 `keyMatched≥2 或 keyCoverage≥0.25`（关键词≥3 时）；相对分 < 头部×0.60 丢弃；单文档 ≤4 块；总数 ≤ min(topK, 8)。

这套启发式针对当前演示语料调过参（附录 A 有 before/after）。**换语料后必须重跑评测**，不要盲信阈值（R-09）。

### 3.7 Agent 图与回退（`agent.py`）

| 节点 | 职责 | 产物 |
| --- | --- | --- |
| understand | 意图正则分类、记忆取最近 6 条、追问改写（前缀/指代/短句） | intent/rewrittenQuery/history/trace |
| retrieve | 调 `retrieval.search`（候选扩召回） | search_result/trace |
| prefetch | `_select_evidence`；不足则直接生成拒答文案并结束 | picked/sources/confidence/trace |
| compose | LLM 可用且未触密级 → 组装 messages 走流式；否则抽取式 `compose_answer` + 引用过滤 | answer 或 llm_messages |

- LangGraph import 失败 → `_run_pipeline` 顺序执行同四个节点（**双实现需保持同步**，维护成本点）。
- 密级判定 `_sensitive_blocked(picked)`：`LLM_ALLOW_SENSITIVE_EXTERNAL=0` 且（KB `allow_external_llm=0` 或 classification∈L3/L4）且 LLM base_url 为公网 → 阻断外发，改本地抽取。**注意它只检查本轮 picked，不检查 history（R-01）**。

### 3.8 Prompt 与上下文预算（`llm.py :: build_messages`）

结构：

```text
system: 角色 + 6 条硬规则（先结论后依据 / 只用本轮来源 / 未提及≠知识库没有 /
        表格数值与算式 / 冲突处理 / 简洁与编号真实）
history: 最近 6 条（assistant 内容去掉 [n] 引用标记，截断 800 字）
user:   「知识库来源：」+ 每源 header(文件名/页/知识库/章节/类型/原文 URL) + snippet(≤3600 字)
        总预算 LLM_CONTEXT_CHARS=24000 字符，超预算的源只保留 header
        + 「用户问题：…」+ 引用与“未提及”措辞提醒
```

已知取舍：按字符截断可能把表格拦腰切断（R-26）；history 以原始 role 消息注入，靠 system 规则约束其“仅作指代”（R-01 的根因之一）。

### 3.9 流式输出与 SSE 协议

`POST /api/chat`（`routers/chat.py`）事件顺序：

| event | 载荷要点 | 前端处理（EmployeeChat.vue） |
| --- | --- | --- |
| session | sessionId | 绑定路由 `/chat/:id`、插入会话列表 |
| trace | 单条 stage/tool | 直播四步进度条 |
| sources | sources/confidence/rewrittenQuery/intent | 填充参考来源面板 |
| delta | text 增量 | 追加气泡内容、自动滚动 |
| done | messageId/usage/latencyMs/retrievalMs/confidence/sources/trace/generator/model/**answer**/citedNumbers | 收尾、用 answer 覆盖流式文本（引用清理后）、刷新会话 |
| error | （仅 jobs SSE 使用） | chat 目前**不发 error 事件**：中途异常会静默截断（R-20） |

断连与中断：

- 前端 `AbortController.abort()` → 后端 `asyncio.CancelledError` / `request.is_disconnected()` → 已生成部分 + “> 已停止生成。” 落库；
- LLM 流式失败且无文本 → 回退抽取式并追加 trace「LLM 暂不可用…」；有部分文本 → 保留并追加中断说明。

任务进度 SSE：`GET /api/jobs/{id}/events`，0.4s 轮询 DB，快照变化才发 `job` 帧，终态后关闭。

### 3.10 溯源、引用校验与反馈

- 来源编号 `n` 与注入顺序一致；前端 `[n]` 渲染为可点击 citation（`format.js :: inline`），点击定位来源卡片；
- LLM 输出越界引用（如只有 5 源却出现 `[9]`）在落库前被 `_sanitize_citations` 清除并记 trace；`done.answer` 回传清理后全文；
- `citedNumbers` 落库，来源卡片显示「已引用/未引用」（旧消息无该字段则不显示徽章）；
- 赞踩写 `message_feedback`，并尝试按“会话+问题文本”回写 `query_logs.feedback`（文本匹配脆弱，R-22）。

### 3.11 模型配置中心与向量重建（`model_config.py` + `routers/model_config.py`）

- 配置三组：llm / embedding / reranker；保存即生效（改写模块级 `config.*`），Fernet 加密存 `app_meta.model_config_enc`，接口只回掩码；
- 留空 API Key = 保持原值；`clear_api_key=true` 才清除；
- `enabled_mode`: auto（有 key 才启用）/ on（强制，适合免密钥本地模型）/ off；
- Embedding 任一字段变化 → 后台线程全量重算 + 重建向量索引；状态机 `idle→准备重建→重新向量化(0–80%)→重建向量索引(88%)→完成/失败`，运行中再次保存会置 pending 并在本轮结束后重跑；
- 重启恢复：lifespan 先 `load_saved_config()` 再做签名一致性自检，因此**中断的重建会在下次启动被修复**；
- 连接测试 `test_target` 用当前表单值探活，不落库。

### 3.12 在线文档连接器与增量同步（`connectors/`）

- 三个 provider：yuque（OpenAPI token）、feishu（app_id/secret + wiki/docx/sheet/bitable）、tencent_docs（OAuth2 / cookie / URL 导入）；
- 凭证 Fernet 加密；`sync_engine.sync_source` 拉列表 → 逐篇 fetch → `sha256(buf)` 与 `external_version/updated_at` 比对 → 无变化零重算；
- URL 导入 `import_url` 走 `url_parser` 识别 provider/space/slug/token；无显式 source 时取“该 provider 最近启用的一条”（歧义点 R-39）；
- 定时：`data_sources.sync_cron` 支持 `interval:秒` 与 5 段 cron（**星期段被忽略、仅 UTC**，R-19）。

### 3.13 任务队列与调度（`jobs.py`）

- `ThreadPoolExecutor(max_workers=2)` + `ingest_jobs` 表记录状态；SSE 轮询展示；
- 调度线程 20s  tick：扫 enabled 且有 cron 的源，避开同 source 的 queued/running 任务，计算 next_sync_at 后提交；
- **进程内**：启动时 `recover_interrupted_jobs()` 把遗留 queued/running 标记为 `interrupted`；`POST /api/jobs/{id}/retry` 可重试 source_sync/reindex（upload 需重新上传）；退出时 `jobs.shutdown()` 取消未完成任务。多 worker 仍会重复调度，需远程 Milvus + 单调度实例（R-06 已修复 / R-10 约束仍在）。

---

## 4. 前端架构

### 4.1 路由与权限守卫（`frontend/src/router.js`）

| 路径 | 布局 | 视图 | 守卫 |
| --- | --- | --- | --- |
| `/login` | — | Login | public；已登录按角色跳 `/admin/dashboard` 或 `/chat` |
| `/` | — | redirect → `/chat` | — |
| `/chat`、`/chat/:sessionId` | PortalLayout | EmployeeChat | requiresAuth |
| `/admin` | AdminLayout | redirect → dashboard | requiresAuth + requiresAdmin |
| `/admin/dashboard` | AdminLayout | Dashboard | 同上 |
| `/admin/kbs` / `sources` / `upload` / `documents` | AdminLayout | KnowledgeBases / DataSources / Upload / Documents | 同上 |
| `/admin/chunks/:docId?` / `/admin/retrieval/:docId?` | AdminLayout | Chunks / Retrieval | 同上 |
| `/admin/logs` / `users` / `model-config` | AdminLayout | Logs / Users / ModelConfig | 同上 |
| 其它 | — | redirect → `/` | — |

守卫逻辑：`beforeEach` 先 `ensureAuthLoaded()`（`GET /api/auth/session` 公开探测，未登录返回 200；`GET /api/auth/me` 仍返回 401，Cookie 或 Bearer 均可），未登录跳 login 并带 `redirect`；非 admin 访问 admin 跳 `/chat`。**注意后端才是权限权威**，前端守卫只是体验层。

### 4.2 状态与客户端

- `store.js`：全局 `reactive({route,param,stats,services,online,loading,refreshing,toasts})`；`refreshStats` 带 3 次重试；`toast` 4.2s 自动消失；`updateRouteCompat` 维护旧路由 id 兼容（R-34）。
- `lib/auth.js`：`auth` reactive + `ensureAuthLoaded/login/logout/refreshAuth`；登录成功把 token 存 localStorage（`rag_token`）并同时依赖 HttpOnly Cookie（**双通道令牌**，R-12）。
- `lib/api.js`：统一 `request/requestForm/streamSSE`；错误统一抛 `Error(message)` 且带 `status`；`streamChat` 与 `streamJobEvents` 手工解析 SSE 帧（`event:`/`data:`，空行分帧）。
- `lib/nav.js`：`mapLegacy` 把旧 hash 路由映射到新路径（历史包袱，R-34）。
- `lib/format.js`：时间/字节/文件徽章 + **渲染管线**（见 4.4）。

### 4.3 页面与组件清单

| 文件 | 行数级 | 职责 | 备注 |
| --- | --- | --- | --- |
| views/EmployeeChat.vue | ~507 | 员工问答：会话列表/流式/来源面板/原文预览/赞踩/重命名 | 最大组件，建议拆分（R-41） |
| views/admin/ModelConfig.vue | ~640 | 三组模型配置、测试、保存、重建进度、未保存守卫 | 含路由离开确认 |
| views/Upload.vue | ~276 | 文件/文本/URL 三 tab + 六步进度（SSE） | 单文件上传 |
| views/Documents.vue | ~209 | 文档列表/筛选/重建/删除 | 全量拉取+前端过滤（R-17） |
| views/Chunks.vue | ~299 | Chunk 分页/编辑/启停/删除 | 编辑触发重嵌入 |
| views/Retrieval.vue | ~197 | 检索调试：mode/topK/KB/文档过滤 + 分数明细 | 直连 `/api/retrieval` |
| views/Dashboard.vue | ~164 | 统计卡片/最近文档/会话/7 日活动 | 依赖 `/api/stats` |
| views/admin/{KnowledgeBases,DataSources,Users,Logs}.vue | 117–275 | 知识库与授权 / 数据源与同步 / 成员 / 问答日志 | — |
| views/Chat.vue | ~479 | **死代码**（未被路由引用） | 删除（R-33） |
| components/MarkdownView.vue | 24 | `renderMarkdown` + v-html + citation 点击 | 转义后渲染，安全 |
| components/{Modal,ToastHost,PageHeader,Icon,AppSidebar}.vue | — | 通用 UI | Modal 有 ESC/焦点但无 focus trap |
| layouts/{PortalLayout,AdminLayout}.vue | 127/24 | 顶栏（KB 选择+模式徽章+30s 健康轮询）/ 侧栏+stats | — |

### 4.4 渲染与安全（已验证）

- `format.js :: renderMarkdown`：**先 `escapeHtml` 再做 Markdown 变换**（标题/列表/表格/代码/引用/链接），链接仅允许 `https?` 且 `rel="noreferrer"`；因此文档内容/LLM 输出中的 `<script>`、`onerror=` 等不会执行 → **无存储型 XSS**（这是做对了的点，改动渲染管线时务必保持“先转义”顺序）。
- `renderSnippet/highlightRaw/renderTablePreview` 同样先转义再插高亮 span；`v-html` 仅出现在 MarkdownView / Chunks / Retrieval / EmployeeChat（及死代码 Chat.vue）。
- 仍需注意：`highlightHtml(escaped, terms)` 在**已转义 HTML** 上做字符串替换，若 terms 命中标签/属性文本可能破坏结构（非 XSS，但会花屏）；建议改为 DOM 级高亮。
- 令牌双通道（Cookie + localStorage）意味着一旦未来引入 XSS，localStorage 副本可被读走；建议只留 HttpOnly Cookie + CSRF 防护（R-12/R-24）。

### 4.5 样式体系

- 单文件 `styles.css`（1262 行）+ 组件 `<style scoped>`；设计变量集中在 `:root`（`--bg/--ink/--muted/--line/--blue/--green/--red/--amber/--violet/--radius/--shadow/--font/--mono`）。
- 约定：卡片 `.card`、页头 `.page-head`、按钮 `.btn(.primary/.soft/.danger/.ghost/.sm/.xs)`、表单 `.field/.input/.select/.textarea/.form-row/.form-hint/.check-line`、徽章 `.badge(.gray/.blue/.green/.red/.amber/.violet)`、表格 `.data-table`、开关 `.switch`。
- 新人改样式优先复用变量与既有类；避免再往 styles.css 堆页面级规则（R-41）。

---

## 5. 运行手册

### 5.1 环境要求

- Python 3.12（setup.sh 会回退 3.11/3）；Node ≥ 18（Docker 用 22）；npm。
- macOS 想要 Vision OCR：普通用户终端 + Xcode CLT（clang）；Linux/Docker：tesseract（镜像已含）或可选 `rapidocr-onnxruntime`。
- 端口：后端 8787、Vite 5173（preview 4173）、Docker 80→8080、Milvus 19530/9091。

### 5.2 常用命令

| 命令 | 作用 |
| --- | --- |
| `npm run setup` | 建 venv、装后端依赖、装前端依赖 |
| `npm run dev` | 并行起 uvicorn(--reload) + Vite |
| `npm run dev:backend` / `dev:frontend` | 单独起某一端 |
| `npm run test:backend` | `cd backend && pytest`（23 用例） |
| `npm run build` / `preview` | 前端生产构建 / 预览 |
| `npm run seed` / `seed:reset` | 注入演示数据 / 强制清库重注（**会删业务表数据，慎用**） |
| `npm run refresh-demo` | 仅重跑演示文档与演示会话 |
| `docker compose up --build` | 单容器 + Milvus standalone |
| `backend/.venv/bin/python -m app.seed --force` | 同 seed:reset |

手工验证接口（先登录拿 Cookie）：

```bash
curl -s -c /tmp/c.txt -X POST http://127.0.0.1:8787/api/auth/login \
  -H 'Content-Type: application/json' -d '{"username":"admin","password":"<密码>"}'
curl -s -b /tmp/c.txt http://127.0.0.1:8787/api/health | python3 -m json.tool
curl -s -b /tmp/c.txt -X POST http://127.0.0.1:8787/api/retrieval \
  -H 'Content-Type: application/json' -d '{"query":"一线城市住宿标准","topK":8,"mode":"hybrid"}'
```

### 5.3 环境变量全表（`backend/.env.example` + 代码实际读取）

| 变量 | 默认 | 作用 | 注意 |
| --- | --- | --- | --- |
| `PORT` | 8787 | 仅 `python -m app.main` 直跑时生效 | npm/docker 脚本里端口是写死的 |
| `SEED` | 0 | 启动注入演示数据 | 默认不注入；演示用 `npm run seed`（R-08 已修复） |
| `SEED_DEMO_USERS` | 0 | 额外创建 staff/staff123 演示账号 | 生产保持 0 |
| `DATA_DIR` / `DB_PATH` | backend/data / …/rag.db | 数据目录 / SQLite 路径 | **.env 里写无效**（R-05），需用真实环境变量 |
| `VECTOR_BACKEND` | auto | auto/milvus/sqlite | auto=优先 Milvus 失败回退 SQLite |
| `MILVUS_URI` | ./data/milvus.db | Lite 文件或 `http://host:19530` | 相对路径相对 backend/ 解析 |
| `MILVUS_TOKEN` / `MILVUS_COLLECTION` | 空 / rag_chunks | 远程鉴权 / 集合名 | — |
| `LLM_ENABLED` | auto | auto/on/off → `LLM_ENABLED_MODE` | 命名不一致易混（env 叫 ENABLED，代码叫 ENABLED_MODE） |
| `LLM_API_KEY`/`OPENAI_API_KEY` | 空 | LLM 密钥 | 管理后台保存后**数据库配置优先于 env** |
| `LLM_BASE_URL`/`LLM_MODEL` | openai / gpt-4o-mini | OpenAI 兼容端点 | 密级外发判定看 host 是否公网 |
| `LLM_TEMPERATURE`/`LLM_TIMEOUT`/`LLM_CONTEXT_CHARS` | 0.2 / 90 / 24000 | 采样/超时/上下文字符预算 | 后台可改 |
| `LLM_ALLOW_SENSITIVE_EXTERNAL` | 0 | 允许 L3/L4 外发 | 保持 0 |
| `EMBEDDING_PROVIDER` | auto | auto/openai/hash | auto=有 key 用远程否则 hash |
| `EMBEDDING_API_KEY`/`BASE_URL`/`MODEL`/`TIMEOUT` | 继承 LLM / … / text-embedding-3-small / 60 | 向量服务 | 换模型触发全量重建 |
| `HASH_EMBED_DIM` | 512 | hash 向量维度 | 改动=签名变化=重建 |
| `EMBEDDING_BATCH_SIZE`/`MAX_RETRIES` | 32 / 3 | 批量与重试 | 重试间隔 1/2/4…≤8s |
| `RERANKER_PROVIDER`/`BASE_URL`/`API_KEY`/`MODEL`/`RERANK_TOP_N`/`RERANK_TIMEOUT` | none / 继承 / 继承 / bge-reranker-v2-m3 / 30 / 30 | 精排 | none=关闭 |
| `CORS_ORIGINS` | localhost:5173,127.0.0.1:5173,4173… | 允许来源 | `*` 会关闭 credentials |
| `AUTH_SECRET` | 空→随机存 app_meta | HMAC 令牌密钥 | 多副本必须显式设置同值 |
| `AUTH_TOKEN_DAYS` | 7 | 令牌有效期 | 无吊销机制（R-12） |
| `ADMIN_USERNAME`/`ADMIN_PASSWORD` | admin / 空 | 首启管理员 | 空密码=随机并打印日志 |
| `APP_SECRET_KEY` | 空→随机存 app_meta | Fernet 主密钥 | 与密文同库（R-13） |
| `OCR_ENGINE` | auto | auto/vision/rapidocr/tesseract | — |
| `OCR_AUTO_BUILD` | 0 | 启动自动 clang 编译 Vision | 仅 macOS 有意义 |
| `FRONTEND_URL` | http://localhost:5173 | OAuth 回跳前端地址 | — |
| `SYNC_TZ` | UTC | 定时同步时区（IANA 名） | R-19 已修复 |
| `MEMORY_TURNS` | 6 | 多轮记忆携带的历史消息条数 | R-48 |
| `RATELIMIT_BACKEND` | sqlite | 限流计数存储：sqlite（多 worker 共享）/ memory（单 worker） | R-52 |
| `LOG_RETENTION_DAYS` | 0 | 问答日志保留天数（0=不清理）；调度器每日自动 purge | R-48 |
| `COOKIE_SECURE` | 随 FRONTEND_URL https 自动 | Cookie Secure 标志 | 跨域 HTTPS 部署需显式 1（R-24） |
| `YUQUE_TOKEN`/`FEISHU_APP_ID`/`FEISHU_APP_SECRET`/`TENCENT_*` | 空 | 无数据源记录时的 URL 导入回退凭证 | **未写进 .env.example**（文档缺口） |
| 前端 `VITE_API_BASE` | 空 | 生产 API 地址 | 空=同源（nginx 代理） |

### 5.4 首次登录

- 首启且未设 `ADMIN_PASSWORD`：日志打印一次性随机密码（`初始管理员账号: admin 密码: …`），登录后请尽快改密（目前只能由管理员在成员管理改，R-11）。
- 演示账号仅在 `SEED_DEMO_USERS=1` 时创建（staff/staff123）。

### 5.5 Docker 拓扑与注意

```text
browser → nginx:80 (SPA + /api 反代, proxy_buffering off, 300s)
             └→ uvicorn:8787 (单 worker)
                   ├→ SQLite (volume rag_data)
                   ├→ uploads (volume rag_data)
                   └→ Milvus standalone:19530 (volume milvus_data, embedded etcd)
```

- `client_max_body_size 64m` 与后端单文件 30MB 限制并存：多文件总和超 64m 会被 nginx 直接 413（HTML 错误页，前端只能报通用错误）。
- 镜像以 root 运行、compose 把 19530 暴露到宿主机、无 `restart` 策略、无 TLS/安全头（R-25/R-24）。
- 健康检查打 `/api/health`（公开、含 runtime 模式信息）。

### 5.6 测试与质量门禁（现状）

- 后端 66 用例（含评审修复回归 21 例、交付能力 9 例、规模化 4 例、解析器 fixture 8 例、黄金集评测门禁 1 例）：RBAC/越权、路径穿越与错误脱敏、FTS5+ chat SSE + 引用守卫、密级外发阻断、连接器 mock、加密/URL 解析/调度、模型配置（掩码/持久化/分块保存/重建/LLM 流式 E2E）、检索质量（噪声剔除/章节匹配/拒答/追问/提示词/引用清理）。
- 运行方式：`conftest.py` 在 import 前设置临时 `DATA_DIR/DB_PATH/MILVUS_URI/VECTOR_BACKEND=sqlite/SEED=0/ADMIN_PASSWORD`，**依赖 import 顺序**，新增测试不要提前 import app。
- 前端 6 个 node:test 用例（`npm run test:frontend`，覆盖转义/渲染/表格/链接安全）；CI（`.github/workflows/ci.yml`）跑 pytest + build + 前端测试；黄金集评测入库为 `tests/test_eval_golden.py`（R-09 已修复）。
- 仍缺口：lint/type 检查、组件级测试、styles 拆分（R-41）。

---

## 6. API 一览

权限列：`pub`=公开；`user`=登录用户；`admin`=管理员；`own`=仅本人资源。

| Method | Path | 权限 | 说明 |
| --- | --- | --- | --- |
| POST | /api/auth/login | pub | 登录，Set-Cookie + 返回 token |
| POST | /api/auth/logout | user | 清 Cookie 并吊销该用户全部令牌（R-12 已修复） |
| POST | /api/auth/password | user | 自助改密（验旧密码 + 强度校验 + 吊销旧令牌） |
| GET | /api/auth/me | user | 当前用户 + 可访问知识库摘要 |
| GET | /api/health | pub | 状态 + runtime(llmMode/embedding/reranker) + services |
| GET | /api/stats | admin | 总览统计（文档/会话/日志/7 日活动/services） |
| POST | /api/retrieval | admin | 检索调试（hybrid/vector/bm25 + 分数明细） |
| GET | /api/logs | admin | 问答日志（limit/insufficient 过滤） |
| GET | /api/events | admin | 最近入库事件 |
| GET/POST | /api/kbs | admin | 知识库列表/创建 |
| PATCH/DELETE | /api/kbs/{id} | admin | 更新/删除（默认库与有文档的库禁删） |
| GET/PUT | /api/kbs/{id}/permissions | admin | 授权查看/整体替换 |
| GET/POST | /api/users | admin | 成员列表/创建 |
| PATCH/DELETE | /api/users/{id} | admin | 更新/删除（保留至少一个启用 admin） |
| GET/POST | /api/sources | admin | 数据源列表/创建（凭证加密） |
| PATCH/DELETE | /api/sources/{id} | admin | 更新/删除 |
| POST | /api/sources/{id}/test | admin | 连接测试 + 空间列表 |
| POST | /api/sources/{id}/sync | admin | 手动同步（force 可选） |
| GET | /api/sources/oauth/tencent_docs/start | admin | 生成授权 URL |
| GET | /api/sources/oauth/tencent_docs/callback | **pub** | OAuth 回跳（**无鉴权/无签名 state，R-03**） |
| POST | /api/ingest/url | admin | 在线文档 URL 导入 |
| GET | /api/jobs | admin | 任务列表 |
| GET | /api/jobs/{id} | admin | 任务详情 |
| GET | /api/jobs/{id}/events | admin | SSE 进度 |
| POST | /api/jobs/{id}/retry | admin | 重试 interrupted/failed 的 sync/reindex 任务 |
| POST | /api/admin/rebuild-fts | admin | 全量重建 FTS5 索引 |
| PATCH | /api/documents/{id} | admin | 重命名 / 跨知识库移动（同步 FTS 与向量归属） |
| GET | /api/admin/readiness | admin | 生产就绪体检（fail/warn/ok + 修复指引） |
| GET | /api/logs/export | admin | 问答日志 CSV 导出（UTF-8 BOM，Excel 可直接打开） |
| POST | /api/admin/purge-logs | admin | 按保留期清理问答日志 |
| GET | /api/metrics | pub(聚合) | Prometheus 文本指标（计数/库存/活跃任务/uptime） |
| GET | /api/documents | admin | 文档列表（q/status/kb/kb_id 过滤，无分页） |
| POST | /api/documents/upload | admin | multipart 多文件 → 202 + jobIds |
| POST | /api/documents | admin | legacy base64 上传（同步） |
| POST | /api/ingest/text | admin | 粘贴文本入库 |
| GET | /api/documents/{id} | admin | 详情 + sections + chunks + events |
| GET | /api/documents/{id}/file | user( KB 授权) | 源文件下载/内联（nosniff） |
| GET | /api/documents/{id}/preview | user(KB 授权) | 预览元信息（pdf/image/text/online） |
| POST | /api/documents/{id}/reindex | admin | 重建索引（同步执行+job 记录） |
| DELETE | /api/documents/{id} | admin | 物理删除（文档/块/FTS/向量/源文件） |
| GET | /api/chunks | admin | 分页列表（doc/kb/type/enabled 过滤） |
| GET/PATCH/DELETE | /api/chunks/{id} | admin | 详情/编辑(重嵌入+FTS)/删除 |
| GET/POST | /api/sessions | own | 会话列表（q/page/pageSize/hasMore）/创建 |
| GET/PATCH/DELETE | /api/sessions/{id} | own | 详情(含 messages)/重命名/删除 |
| POST | /api/chat | own | SSE 问答主链路 |
| POST | /api/messages/{id}/feedback | own | 赞踩 |
| POST | /api/messages/{id}/regenerate | own | 重新生成（**同步非流式**，R-21） |
| GET/PUT | /api/model-config | admin | 读取(掩码)/保存并生效 |
| POST | /api/model-config/test | admin | 连接测试（llm/embedding/reranker） |

---

## 7. 工程评审：问题与优化清单

### 7.1 评审方法与范围

- 范围：`backend/app/**`、`backend/tests/**`、`frontend/src/**`、`docker/**`、`scripts/**`、依赖与配置、README 与实跑行为。
- **时点说明**：§7.2–§7.5 描述的是评审时点的问题；修复落地与验证情况见 §7.7。
- 方法：逐文件阅读 + 关键路径实跑（pytest 23 用例、前端 build、检索/问答/模型配置链路实测、Milvus Lite 锁冲突复现）。
- 分级：
  - **P0**：安全/合规/数据正确性风险，或会导致生产事故，建议本迭代修复；
  - **P1**：明显功能缺陷、可扩展性/可维护性瓶颈、质量保障缺口，1–2 个迭代内修复；
  - **P2**：体验/性能/健壮性改进，排期跟进；
  - **P3**：卫生类（死代码、命名、文档），随手清理。
- 每条给出：位置 / 现象 / 影响 / 建议 / 验收标准。编号 `R-xx` 请在 PR 与排期中引用。

### 7.2 P0（立即处理）

#### R-01 历史消息绕过密级外发保护
- 位置：`backend/app/agent.py :: _node_compose / _sensitive_blocked`、`backend/app/llm.py :: build_messages`
- 现象：外发阻断只检查**本轮 picked** 的 classification / allow_external_llm；而 `build_messages` 会把最近 6 条 history（可能含上一轮 L3/L4 原文片段或答案）原样发给公网 LLM。
- 影响：合规承诺（“L3/L4 不外发”）存在绕过路径；会话跨知识库切换时尤其容易触发。
- 建议：① 组装 messages 前对 history 做同源密级检查（记录每条消息来源 KB 的 classification，可在 `messages.meta` 增加 `kbClassification`）；② 命中高密级历史时裁剪/摘要化或整轮改用本地抽取；③ 增加回归测试：先问 L3 库再问 L2 库，断言外发 payload 不含 L3 文本。
- 验收：新增用例通过；`LLM_ALLOW_SENSITIVE_EXTERNAL=0` 时任何外发请求体不含高密级原文。

#### R-02 登录/问答/上传缺少速率限制与账户锁定
- 位置：`backend/app/routers/auth.py :: login`、`routers/chat.py :: chat`、`routers/documents.py :: upload_documents`
- 现象：无失败计数、无锁定、无 IP/用户级限流；PBKDF2 200k 迭代只能拖慢单次尝试。
- 影响：口令爆破、LLM 额度被刷、上传打满磁盘/内存。
- 建议：引入轻量限流（内存令牌桶或 `slowapi`）：login 5 次/分钟/IP + 连续失败 10 次锁 15 分钟；chat 每用户 N 次/分钟；upload 每用户并发与总量配额；记录安全审计事件。
- 验收：压测脚本触发 429；锁定后正确口令也被拒直至解锁；审计表/日志可查。

#### R-03 腾讯文档 OAuth 回调未鉴权且 state 可预测
- 位置：`backend/app/routers/sources.py :: tencent_oauth_callback`（`GET /api/sources/oauth/tencent_docs/callback`）
- 现象：回调公开可达；`state` 直接等于 `source_id`，无签名/nonce/过期；任何知道 source_id 的人都能构造回调把**攻击者的授权码**绑到受害者的数据源上（授权 CSRF / 凭证替换）。
- 影响：数据源被绑定到攻击者账号，后续同步拉取攻击者内容进入企业知识库（内容投毒）。
- 建议：state = `HMAC(source_id + nonce + exp)` 并存 nonce 于 `app_meta`/session；回调校验签名与过期；回调要求登录态或一次性 token；失败不写凭证。
- 验收：伪造/过期/重放 state 均 400；正常流程不受影响；新增用例覆盖。

### 7.3 P1（1–2 个迭代）

#### R-04 reasoning_content 兜底把思维链当答案
- 位置：`backend/app/llm.py :: stream_answer`（`if not saw_content and reasoning_parts: yield text[:4000]`）
- 现象：模型只流式输出 reasoning 时，把推理过程直接当最终答案展示给用户。
- 影响：泄露内部推理、答案不可读、引用缺失；与“只依据来源回答”的产品承诺冲突。
- 建议：删除该兜底；改为抛错触发抽取式回退（已有 fallback 路径），或输出固定提示“模型未返回有效回答”。
- 验收：mock 仅 reasoning 的流 → 走 fallback 且 trace 有说明；用户侧不出现推理文本。

#### R-05 `.env` 加载顺序导致 DATA_DIR/DB_PATH 不生效
- 位置：`backend/app/config.py`（模块顶部先算 `DATA_DIR/UPLOAD_DIR/DB_PATH`，之后才 `_load_env_file()`）
- 现象：在 `backend/.env` 写 `DATA_DIR=/x` 无效；只有真实环境变量生效。`MILVUS_URI` 默认值也基于旧 DATA_DIR。
- 影响：部署/多环境隔离踩坑；测试靠 conftest 设环境变量才正确。
- 建议：把 `_load_env_file()` 移到所有路径计算之前；补 `.env.example` 的 DATA_DIR/DB_PATH 说明；加用例断言 .env 生效。
- 验收：仅改 .env 即可切换数据目录；用例通过。

#### R-06 进程内任务队列重启丢失、无恢复
- 位置：`backend/app/jobs.py`（ThreadPoolExecutor + 调度线程）、`main.py :: lifespan`
- 现象：重启后 `ingest_jobs` 中 queued/running 记录永远停留；lifespan 退出只 stop 调度器，不 shutdown executor、不重排任务。
- 影响：用户看到“永远在上传/同步”；定时同步漏跑。
- 建议：启动时把 queued/running 标记为 `interrupted` 并按类型重排（upload 需源文件仍在；source_sync 可直接重跑）；lifespan 退出 `executor.shutdown(wait=False, cancel_futures=True)`；中期迁移到持久化队列（如 SQLite 表 + 单 worker 轮询，或 RQ/Celery）。
- 验收：kill -9 后重启，任务状态收敛且可重试；UI 有“已中断/重试”入口。

#### R-07 检索每次全量加载 chunk（含向量）
- 位置：`backend/app/retrieval.py :: load_chunks / search`、`vector_store.py :: SqliteVectorStore.search`
- 现象：每次查询 `SELECT … content, vector … FROM chunks`（按 KB/文档过滤后仍可能全库），Python 内做 RRF/余弦。
- 影响：语料上万块后内存与延迟线性恶化；SQLite 回退模式尤甚。
- 建议：① 向量路只取 id+vector（或完全交给 Milvus）；② BM25 路只取 FTS 命中 id，再按需回表 content；③ 为 `_select_evidence` 只加载候选块内容；④ 加缓存（KB 级 chunk 元信息LRU）；⑤ 压测基线（1k/10k/100k 块）。
- 验收：10k 块下 P95 检索延迟与内存占用给出基线并下降 ≥50%。

#### R-08 SEED 默认开启
- 位置：`config.py :: SEED`、`docker-compose.yml`（`SEED: ${SEED:-1}`）
- 现象：任何新环境首启都会注入演示文档与演示会话。
- 影响：生产知识库混入演示数据；演示会话归属首个 admin，造成数据归属混乱。
- 建议：默认 0；演示用独立 profile/命令（`npm run seed`）；compose 提供 `demo` override 文件。
- 验收：全新环境首启 documents=0；演示需显式执行。

#### R-09 质量保障缺口：CI / lint / type / 前端测试 / 解析单测 / 评测集
- 位置：仓库根（无 `.github/`、无 eslint/ruff/mypy 配置）、`backend/tests/`、`frontend/`
- 现象：仅 23 个后端用例；入库解析器（PDF/DOCX/XLSX/PPTX/OCR）无单测；检索阈值靠手工 bench（脚本曾在 /tmp，未入库）；前端零测试。
- 影响：回归靠人肉；切分/检索调参无法量化；新人不敢改。
- 建议：① GitHub Actions：pytest + ruff + frontend build + eslint；② 为每种解析器准备最小 fixture 与断言（表格数/页数/保护块）；③ 把附录 A 的评测脚本与黄金问答集入库 `backend/eval/`，输出 recall@k / 引用准确率 / 拒答准确率，作为调参门禁；④ 前端至少补 format.js 渲染/转义单测与路由守卫单测（vitest）。
- 验收：CI 绿；评测脚本一条命令出报告；阈值变更必须附评测 diff。

#### R-10 Milvus Lite 单进程约束未防护
- 位置：`vector_store.py :: create_vector_store`、`package.json` dev 脚本、README
- 现象：Lite 文件锁独占；`--workers N`、双开服务、或跑服务时另起脚本直连都会失败/回退 SQLite（实测复现锁错误）。
- 影响：误加 worker 后“向量路悄悄失效”（回退 SQLite 仍可用但性能差），或启动报错难排查。
- 建议：启动检测锁冲突并给出明确错误与指引；文档写明“Lite=单进程”；多副本部署强制远程 Milvus；健康检查暴露 vector backend 与 degraded。
- 验收：双进程场景给出可读错误；README/本文已说明（本文 §1.4 已补）。

#### R-11 账号体系薄弱
- 位置：`routers/users.py`（密码 ≥6）、`auth.py`、无自助改密接口
- 现象：弱口令策略、无复杂度/泄露校验、无自助改密、无登录审计、删除用户不清 query_logs 归属。
- 建议：≥10 位 + 复杂度或 passphrase；自助改密（验旧密码）；登录成功/失败审计；删除用户时日志匿名化而非留空 join。
- 验收：策略用例 + 审计记录可查。

#### R-12 令牌不可吊销 + localStorage 副本
- 位置：`auth.py :: create_token/verify_token`、`routers/auth.py :: logout`、`frontend/src/lib/api.js`
- 现象：HMAC 无状态令牌，logout 只清 Cookie；localStorage 仍存可用 token 至 exp（默认 7 天）；改密/停用不使旧 token 失效（停用会在 get_current_user 查 status 时拦截，但改密不会）。
- 建议：只保留 HttpOnly Cookie + SameSite=Strict + CSRF token（或双提交 Cookie）；引入 `token_version`/jti 黑名单使改密与登出可吊销；缩短有效期 + 滑动续期。
- 验收：改密后旧 token 401；登出后 Cookie 与本地均不可用。

#### R-13 Fernet 主密钥与密文同库
- 位置：`connectors/crypto.py :: _fernet`（`APP_SECRET_KEY` 缺省时随机存 `app_meta.app_secret_key`）
- 现象：拿到 rag.db 即拿到主密钥 → 凭证加密形同虚设（仅防“肉眼看到明文列”）。
- 建议：生产强制 `APP_SECRET_KEY` 来自环境/KMS；启动缺失时告警；提供密钥轮换工具（重加密存量凭证）。
- 验收：缺省密钥启动有 WARNING；轮换脚本可重加密全部 data_sources 与 model_config。

#### R-14 知识库 `manage` 权限未实现
- 位置：`routers/kbs.py :: put_permissions`（接受 read/manage）、`auth.py :: allowed_kb_ids/ensure_kb_access`（只看是否存在授权行）
- 现象：UI/接口可授予 manage，但后端没有任何 manage 语义（成员仍不能管理）。
- 影响：权限模型误导管理员。
- 建议：要么实现 manage（允许该成员管理本库文档/数据源），要么从接口与 UI 移除 manage 选项并在文档声明仅 read。
- 验收：语义与 UI 一致；用例覆盖。

### 7.4 P2（排期跟进）

| 编号 | 位置 | 问题 | 建议 | 验收 |
| --- | --- | --- | --- | --- |
| R-15 | ingest.py :: INGEST_LOCK | 全局 RLock 串行所有入库，OCR/Embedding 网络调用持锁 | 锁粒度降到“单文档”；OCR/Embedding 移出锁；队列并发度可配 | 并发上传 3 篇耗时≈单篇×1.2 而非×3 |
| R-16 | routers/documents.py :: upload | `await f.read()` 全量进内存；无文件数/总大小上限 | 流式落盘 + 单请求 ≤N 文件/≤M MB；nginx 与后端限制对齐 | 大文件上传内存平稳；超限 413 JSON |
| R-17 | documents/sessions 列表 | 无分页，前端全量过滤 | 服务端分页+排序+搜索；前端虚拟滚动可选 | 1k 文档列表 P95 < 300ms |
| R-18 | db.py :: ensure_fts / 各写路径 | FTS 靠计数判断+手动维护，失败静默吞掉 | 用触发器或统一 DAO 维护；失败记事件并告警；提供 `rebuild-fts` 运维命令 | 编辑/删除后 FTS 与 chunks 恒一致；漂移可检测 |
| R-19 | jobs.py :: next_run_time | cron 忽略星期段；仅 UTC；`*/N` 用取模近似 | 换 croniter；支持时区配置 | 星期/时区用例通过 |
| R-20 | routers/chat.py | 流中途异常不发 error 事件，前端静默截断 | yield `error` 帧 + 落库 partial + trace 标记 | 断流场景前端有明确错误提示 |
| R-21 | routers/chat.py :: regenerate | 同步等待整段生成，无流式 | 复用 chat 的 SSE 生成器 | 重新生成有流式体验 |
| R-22 | routers/chat.py :: feedback | 按“会话+问题文本”回写 query_logs | 日志表加 message_id 外键直接关联 | 反馈与日志一一对应 |
| R-23 | frontend/src/router.js | 所有视图 eager import，员工端也下载管理代码 | 路由级 `() => import()` 懒加载 + 分包 | 首屏 JS 体积下降 ≥30% |
| R-24 | auth cookie / nginx | Cookie 无 Secure；无 CSP/X-Frame-Options/HSTS；无 TLS 终结说明 | Secure+SameSite=Strict；nginx 加安全头与 TLS 示例 | 安全扫描头齐全 |
| R-25 | Dockerfile / compose | root 运行；19530 暴露宿主机；无 restart/资源限制 | 非 root user；Milvus 端口仅内网；restart: unless-stopped；limits | compose 审计通过 |
| R-26 | llm.py :: build_messages | 字符预算截断可能切断表格/代码块 | 按块完整性截断（整块丢弃或摘要），表格优先保留表头+命中行 | 表格类问答不再出现半行 |
| R-27 | text.py :: count_tokens | 估算与真实 tokenizer 偏差，影响块大小/预算/usage | 可选 tiktoken/模型 tokenizer；或明确标注“估算” | 文档与 UI 标注口径 |
| R-28 | ingest.py :: page_for_offset / start_offset | 非 PDF 页码与 offset 为估算 | 解析器输出真实 page span；MD 用行号映射 | 页码跳转准确率抽检 ≥95% |
| R-29 | model_config.py | 直接改模块级全局配置，非原子；无配置变更审计 | 配置快照对象 + 原子替换；变更写审计表（谁/何时/diff） | 并发请求不见半更新；审计可查 |
| R-30 | model_config.test_target / connectors | 出站 URL 无约束（admin 可指向内网） | 默认禁止私网/环回（可配置白名单）；DNS 重绑定防护 | SSRF 用例拦截 |
| R-31 | 运维 | 无备份/恢复脚本与保留策略 | SQLite+uploads+Milvus 一致性备份脚本；query_logs/messages 保留期 | 恢复演练通过 |
| R-32 | ingest.py 失败分支 | 重索引失败 status=ready 且 error 非空 | 增加 `stale`/`last_error` 分离字段，UI 明示 | 状态语义无歧义 |

### 7.5 P3（卫生类）

| 编号 | 位置 | 问题 | 建议 |
| --- | --- | --- | --- |
| R-33 | frontend/src/views/Chat.vue | 479 行死代码（无路由引用） | 删除 |
| R-34 | lib/nav.js / store.updateRouteCompat | 旧路由兼容层**仍被** Chunks/Retrieval/Dashboard 使用（评审时误判为死代码） | 暂缓：改为显式路由参数传递后再删除 |
| R-35 | db.py chunks.vector_id / ingest.py | 死字段且用 `hash()`（进程间不稳定） | 删列或改确定性 id |
| R-36 | seed.py :: wipe | 不清 chunks_fts / ingest_jobs | 补清或调用 rebuild_fts |
| R-37 | routers/documents.py :: upload_legacy | 14 个位置参数调 ingest_buffer，签名一变就错 | 改关键字参数/DTO |
| R-38 | connectors/crypto.py :: decrypt_credentials | 失败静默返回 {} | 抛错或返回错误标记，同步任务给出可读失败原因 |
| R-39 | sync_engine.import_url | 无 source_id 时任选同 provider 最近启用源 | 要求显式 source 或按 KB 匹配 |
| R-40 | 版本/依赖 | 根 3.0.0 vs 前端 1.0.0；requirements 含 pytest/respx 进生产镜像 | 统一版本；拆 requirements-dev.txt |
| R-41 | styles.css / 大组件 | 1262 行单体 CSS；EmployeeChat/ModelConfig 过大；无组件测试 | 拆模块 CSS/组件；补 vitest |
| R-42 | 全局 | 无请求 ID/结构化日志/指标 | middleware 注入 request-id；JSON 日志；/metrics 可选 |
| R-43 | 仓库 | 项目目录未被独立 Git 跟踪（父仓库 exclude） | 独立仓库 + tag + CHANGELOG |

### 7.6 已验证“做对了”的点（改动时不要破坏）

1. **SQL 全参数化**（含 LIKE/MATCH 构造均走占位符），未发现注入面。
2. **路径穿越防护**：`Path(...).name` + `is_relative_to(UPLOAD_DIR)`，有回归用例。
3. **扩展名白名单 + 内容嗅探编码回退**；HTML 解析先剥 script/style。
4. **前端先转义再渲染**（renderMarkdown/highlightRaw），无存储型 XSS；文件下载 `nosniff` + 白名单内联类型。
5. **密钥掩码**：模型配置/数据源凭证接口只回掩码；留空=保持、显式 clear 才删。
6. **密级默认拒外发** + 公网 host 判定；L3/L4 自动关 allow_external_llm。
7. **引用越界清理 + citedNumbers 落库**；SSE 断连/中断会持久化已生成部分。
8. **Embedding 签名一致性自检**：换模型/中断重建可在启动修复；Milvus 维度变更自动 drop 重建。
9. **会话严格个人隔离**（admin 也只看自己的会话）；KB 授权在检索/预览/文件下载多处校验。
10. **错误脱敏**：500 返回参考码而非堆栈；422 只回前两条校验错误。

---

## 8. 优化路线图（建议排期）

| 阶段 | 内容 | 预估 | 产出 |
| --- | --- | --- | --- |
| 第 1 周 | R-01/R-02/R-03（安全三件）+ R-04/R-05 | 3–4 人日 | 安全回归用例、限流、OAuth 签名 state、.env 修复 |
| 第 2 周 | R-06/R-08/R-10 + R-09 的 CI 与评测集入库 | 3–4 人日 | 任务恢复、SEED 默认 0、CI 绿、`backend/eval/` 报告 |
| 第 3–4 周 | R-07/R-15/R-16/R-17（性能与分页） | 5–6 人日 | 10k 块压测基线、并发入库、分页 API |
| 第 5–6 周 | R-12/R-13/R-11/R-14（账号与权限）+ R-18/R-19 | 5–6 人日 | 可吊销令牌、密钥外置、manage 语义、cron 正确性 |
| 第 7–8 周 | R-20–R-32 体验与健壮性 + R-23 前端分包 | 6–8 人日 | 流式一致性、安全头、备份脚本、首屏体积下降 |
| 持续 | R-33–R-43 卫生类随手清；评测集随语料扩充 | 每迭代 0.5 人日 | 死代码清零、指标与审计完善 |

> 原则：**先安全与正确性，再性能，再体验**；任何检索/切分阈值变更必须附附录 A 评测 diff。

---

## 9. 新人学习路径

### 9.1 七天计划

| 天 | 目标 | 阅读 | 动手 | 产出 |
| --- | --- | --- | --- | --- |
| D1 | 跑起来 + 看懂双门户 | §1、§5；README | setup/dev；登录 admin 与员工；上传一篇 MD | 能描述 6 步入库进度 |
| D2 | 数据模型 | §2；db.py | 用 sqlite3 看 documents/sections/chunks/chunks_fts；对照一篇文档数块 | 画出一篇文档的分层图 |
| D3 | 入库与切分 | §3.1–3.4；ingest.py/text.py | 改 `chunk_section` 的 max_chars 重索引一篇，对比块数/表格保护 | 一篇“参数影响”笔记 |
| D4 | 检索 | §3.5–3.6；retrieval.py/agent.py | 用 `/admin/retrieval` 对比 hybrid/vector/bm25；跑附录 A 脚本 | 一份 recall 观察表 |
| D5 | Agent 与流式 | §3.7–3.10；agent.py/llm.py/routers/chat.py | 抓 SSE 帧（curl -N）；断网/abort 观察回退与落库 | 画出事件时序图 |
| D6 | 前端 | §4；router/store/api/EmployeeChat | 给来源卡片加一个字段展示；跑 build | 一个最小 PR |
| D7 | 运维与评审 | §5.5、§7、§10 | docker compose 起一遍；读 P0 三条并写修复方案 | 评审意见 + 修复计划 |

### 9.2 代码阅读顺序（函数级）

1. `main.py :: lifespan`（启动自检/重建/种子/调度）→ 理解“服务起来时做了什么”。
2. `db.py :: initialize/_migrate/ensure_fts` → 表与迁移策略。
3. `ingest.py :: ingest_buffer → parse_file → score_route → build_sections → split_chunks → chunk_section`。
4. `text.py :: tokenize/tokenize_fts/query_fts_terms/word_terms/count_tokens/embed_hash`。
5. `embeddings.py :: EmbeddingProvider` + `vector_store.py :: create_vector_store/MilvusVectorStore`。
6. `retrieval.py :: search/bm25_scores_fts/maybe_rerank`。
7. `agent.py :: _node_understand/_node_retrieve/_node_prefetch/_select_evidence/_node_compose/compose_answer/persist_turn`。
8. `llm.py :: build_messages/stream_answer`。
9. `routers/chat.py :: chat/generate/finish/_sanitize_citations`。
10. `model_config.py :: apply_settings/save_settings/start_embedding_rebuild`。
11. `jobs.py + connectors/sync_engine.py`。
12. 前端：`router.js → lib/api.js → EmployeeChat.vue(send/done) → lib/format.js`。

### 9.3 动手练习（含验收）

1. **加一个检索模式开关**：在 Retrieval 页支持 `rrf_k` 参数透传（后端 `search(k=…)`），验收：调试页可见不同 k 的排序差异 + 单测。
2. **给 Chunk 增加“命中次数”统计**：检索命中时累加 `chunks.hit_count`（新列+迁移），验收：Chunks 页展示且编辑不丢。
3. **实现 R-04 修复**：reasoning-only 流走 fallback，验收：respx 用例 + 手工 mock。
4. **实现 R-05 修复**：.env 的 DATA_DIR 生效，验收：临时目录用例。
5. **把附录 A 评测脚本入库**：`backend/eval/run_eval.py` + 黄金集，验收：一条命令出 JSON 报告且 CI 可跑。

### 9.4 自测问答

1. 为什么“深圳出差花多少钱”在 hash 向量下可能漏掉《住宿标准》？换真实 Embedding 后为何能召回？
2. RRF 的 k=60 起什么作用？去掉一路召回会怎样？
3. `protected=1` 的块在切分与上下文预算里分别享受什么待遇？当前预算截断还有什么缺陷（R-26）？
4. 一条问答从 HTTP 请求到落库经过哪些 SSE 事件？中断时落库内容是什么？
5. 密级阻断检查的是哪些对象？history 为什么是漏洞（R-01）？
6. 换 Embedding 模型后，哪些副本会重建、哪些不会？签名存在哪？
7. Milvus Lite 为什么不能多 worker？回退 SQLite 后检索行为有何变化？
8. FTS5 行与 chunks 不一致会发生什么？启动时如何发现/修复？
9. 令牌为什么登出后仍可能可用？如何做到可吊销？
10. 评测集为什么必须入库？阈值调参没有评测会带来什么风险？

---

## 10. 故障排查 FAQ

| # | 症状 | 定位 | 处理 |
| --- | --- | --- | --- |
| 1 | 启动报 `DataDirLockedError / another process holds the lock` | 另有进程占用 milvus.db（旧 uvicorn/脚本/测试） | 停掉占用进程；或 `VECTOR_BACKEND=sqlite`；多进程改远程 Milvus |
| 2 | 扫描件入库 failed：`Vision OCR binary unavailable` | macOS 二进制缺失/沙箱限制 | 普通终端编译 `tools/ocr.m` 或 `OCR_AUTO_BUILD=1`；Linux 用 tesseract/rapidocr |
| 3 | 回答一直是“本地检索模式” | `/api/health.runtime.llmMode`；模型配置 enabled_mode=auto 且无 key | 配 key 或选“强制启用”；保存后看概览徽章 |
| 4 | 保存 Embedding 后检索为空/维度不对 | `/api/model-config` 的 rebuild 状态与 `embedding_signature` | 等重建完成；失败看 error；重启会自检修复 |
| 5 | 中文同义/上下位词搜不到 | hash 向量无语义；BM25 词面不重叠 | 配真实 Embedding + Reranker；或用更贴近文档的问法 |
| 6 | 表格答案缺行/半行 | 大表被拆块 + 3600 字符/源截断（R-26） | 提高 topK/LLM_CONTEXT_CHARS；待 R-26 修复 |
| 7 | SSE 无输出/卡住 | nginx buffering/代理超时/后端异常 | 确认 `proxy_buffering off` 与 300s；看后端日志与 trace；注意 R-20 静默截断 |
| 8 | 401/403 循环跳转 | token 过期/CORS origins 不含当前源 | 重新登录；核对 CORS_ORIGINS 与 VITE_API_BASE |
| 9 | 定时同步不跑 | cron 格式/星期不支持（R-19）/next_sync_at | 看 data_sources.next_sync_at 与 ingest_jobs；暂用 interval:秒 |
| 10 | 重启后任务一直 running | 进程内队列丢失（R-06） | 手动重传/重索引；待恢复机制 |
| 11 | .env 改 DATA_DIR 不生效 | R-05 加载顺序 | 用真实环境变量 export；待修复 |
| 12 | 删除文档后仍命中 | FTS/向量残留 | 检查 delete 路径日志；执行全量 rebuild（运维命令待 R-18） |
| 13 | 置信度/耗时口径奇怪 | 旧数据为旧口径（latency 仅检索、confidence 固定 0.8） | 新问答已含生成耗时与证据覆盖度；旧记录不回溯 |
| 14 | 上传大文件报通用错误 | nginx 64m 上限返回 HTML | 对齐限制（R-16）；拆分文件 |
| 15 | 演示数据混进生产 | SEED 默认 1（R-08） | SEED=0；清理演示文档/会话 |

---

## 11. 术语表

| 术语 | 含义 |
| --- | --- |
| RAG | Retrieval-Augmented Generation，先检索证据再让模型作答 |
| Section / Chunk | 章节 / 切分块；Chunk 是检索与引用的最小单位 |
| protected 块 | 表格/代码等结构敏感块，独立成块不做重叠拼接 |
| Embedding / 哈希向量 | 文本→向量；本项目默认哈希向量=词面 bag-of-bigrams，**无语义** |
| Milvus Lite | 单进程嵌入式 Milvus（文件锁）；standalone 为独立服务 |
| BM25 / FTS5 | 词频-逆文档频率打分；SQLite 全文索引虚表 |
| jieba / 二元组 | 中文分词；二元组用于未登录词召回（也带来噪声，需过滤） |
| RRF | Reciprocal Rank Fusion，多路排名融合：Σ 1/(k+rank) |
| Reranker | 交叉编码器精排（bge-reranker / jina） |
| Prefetch | 生成前先完成检索并把证据注入上下文 |
| 证据覆盖度 | 命中关键词的 IDF 加权占比，用于置信度与筛选 |
| SSE | Server-Sent Events，单向流式协议（event/data 帧） |
| LangGraph | 状态图编排框架；本项目四节点 + 条件边 |
| 密级 L1–L4 | 知识库数据分级；L3/L4 默认禁止外发公网 LLM |
| Fernet / HKDF | 对称加密 / 密钥派生；用于凭证与模型配置加密 |
| PBKDF2 / HMAC | 密码哈希 / 令牌签名 |
| RBAC | 基于角色的访问控制（admin/member）+ KB 授权 |
| OCR 路由 | 按文本密度/类型决定原生解析或 OCR |
| 引用编号 [n] | 回答中指向第 n 个注入证据的标记 |
| embedding_signature | provider:model:dim 签名，用于判断是否需重建向量 |
| noiseOnly | 只命中泛词/数字/噪声二元组的候选块，禁止入选证据 |

---

## 12. 附录

### 附录 A：检索质量评测基线（2026-12-16 实测）

语料：11 文档 / 155 chunks（含 85 块的分析报告，占 55%）。模式：hybrid，hash 512 维，无 Reranker。指标：注入证据中“无关来源”占比与关键块召回。

| 问题 | 优化前注入 | 优化后注入 |
| --- | --- | --- |
| 我要在深圳出差 10 天，总共要花多少钱 | 5 条（2 条报告噪声；漏住宿标准） | 4 条全差旅制度（住宿标准仍需真实 Embedding 才能召回） |
| 专业版一年多少钱？包含多少知识库容量？ | 7 条（4 条无关） | 2 条全价格政策 |
| 客户 P1 故障多久内要恢复？ | 5 条（2 条无关） | 4 条全 P1 SOP |
| 访客的临时通行卡可以带进研发区吗？ | 6 条（2 条报告噪声） | 3 条（访客规范为主） |
| 客户案例中华东银行上线后的效果怎么样？ | 8 条（7 条无关） | 4 条全客户案例（含《四、项目成果》） |
| 公司股票代码是多少？ / 今天上海天气怎么样？ | 拒答 | 拒答（保持） |

复现脚本（建议入库为 `backend/eval/run_eval.py`，R-09）：

```python
import sys, json
sys.path.insert(0, "backend")
from app import agent, retrieval, model_config, ingest
from app.embeddings import get_embedding_provider
from app.vector_store import SqliteVectorStore

model_config.load_saved_config()
ingest.set_vector_store(SqliteVectorStore(get_embedding_provider()))  # 服务运行时勿直连 Lite 文件
GOLDEN = [
    ("专业版一年多少钱？包含多少知识库容量？", {"2026 年产品价格与折扣政策.pdf"}),
    ("客户 P1 故障多久内要恢复？", {"客户成功 P1 故障响应 SOP.md"}),
    ("一线城市普通员工住宿标准是多少？", {"员工差旅与费用报销制度 V3.2.md"}),
    ("公司股票代码是多少？", set()),  # 期望拒答
]
report = []
for q, expect_docs in GOLDEN:
    res = retrieval.search(q, top_k=24, mode="hybrid")
    sel = agent._select_evidence(res, q, agent.detect_intent(q), 8)
    docs = {h["docName"] for h in sel["picked"]}
    report.append({
        "q": q, "sufficient": sel["sufficient"],
        "precision": (len(docs & expect_docs) / len(docs)) if docs else (1.0 if not expect_docs else 0.0),
        "recall": (len(docs & expect_docs) / len(expect_docs)) if expect_docs else (1.0 if not sel["sufficient"] else 0.0),
        "picked": sorted(docs),
    })
print(json.dumps(report, ensure_ascii=False, indent=2))
```

> 注意：脚本用 SQLite 向量副本是为了**不和服务抢 Milvus Lite 锁**；结论与 Milvus 路一致（同向量同余弦）。换语料/换模型后必须重跑并更新本表。

### 附录 B：已知边界与限制

1. hash 向量无语义；同义/上下位/跨语言召回依赖真实 Embedding。
2. 非 PDF 页码与 chunk offset 为估算（R-28）。
3. Milvus Lite 单进程；多副本需远程 Milvus（R-10）。
4. 任务队列/调度进程内；重启丢执行中任务（R-06）。
5. SQLite 单机写并发有限；大规模需换 Postgres + 独立向量服务（R-07 的延伸）。
6. OCR 平台差异（macOS Vision / Linux tesseract / 可选 RapidOCR）。
7. token 数为估算；上下文预算按字符（R-26/R-27）。
8. UI 仅中文；无多租户配额/计费；无审计与指标体系（R-42）。
9. 令牌无吊销、密钥与密文同库（R-12/R-13）。
10. 检索/切分阈值为演示语料调参结果，换语料需重评测（R-09）。

### 附录 C：关键文件索引

| 文件 | 关键函数 | 一句话职责 |
| --- | --- | --- |
| backend/app/main.py | lifespan / ensure_embedding_consistency | 启动装配与自检 |
| backend/app/db.py | initialize / _migrate / ensure_fts / transaction | 存储与迁移 |
| backend/app/ingest.py | ingest_buffer / parse_file / score_route / chunk_section / split_large_table / delete_document / reindex_document | 入库全链路 |
| backend/app/text.py | tokenize / tokenize_fts / query_fts_terms / word_terms / count_tokens / embed_hash | 文本与向量基础 |
| backend/app/retrieval.py | search / bm25_scores_fts / maybe_rerank | 混合检索 |
| backend/app/agent.py | _node_* / _select_evidence / compose_answer / persist_turn / rewrite_query | Agent 与证据 |
| backend/app/llm.py | build_messages / stream_answer | Prompt 与流式 |
| backend/app/model_config.py | apply_settings / save_settings / test_target / start_embedding_rebuild / reembed_all_chunks | 模型配置中心 |
| backend/app/vector_store.py | create_vector_store / MilvusVectorStore / SqliteVectorStore | 向量存储 |
| backend/app/jobs.py | submit_job / scheduler_loop / next_run_time | 任务与调度 |
| backend/app/routers/chat.py | chat / generate / finish / _sanitize_citations / regenerate | 问答主链路 |
| backend/app/connectors/sync_engine.py | sync_source / import_url | 在线文档同步 |
| frontend/src/lib/api.js | request / streamSSE / streamChat / streamJobEvents | 客户端与 SSE |
| frontend/src/lib/format.js | renderMarkdown / escapeHtml / renderSnippet / highlightRaw | 安全渲染 |
| frontend/src/views/EmployeeChat.vue | send / done / abort | 员工问答交互 |
| frontend/src/views/admin/ModelConfig.vue | save / test / startPolling / 路由离开守卫 | 模型配置交互 |

### 附录 D：文档维护约定

- 本文与代码同仓评审：改动 §3 链路 / §6 API / §7 清单时同步更新对应小节与编号。
- 新增评审条目追加编号（不复用），修复后在条目下追加“已修复于 <commit/日期>”。
- 评测基线（附录 A）每次调参/换语料/换模型后重跑并替换表格。
- 新人入职第一周结束时应能完成 §9.4 自测 ≥8/10。


---

## 7.7 修复落地记录（2026-12-16）

验证方式：`npm run test:backend`（53 用例）、`npm run test:frontend`（6 用例）、`npm run build`（首屏 JS 257KB → 125KB）。

| 编号 | 状态 | 落地内容 | 回归用例 |
| --- | --- | --- | --- |
| R-01 | 已修复 | 消息 meta 记录 `kbClassification/allowExternalLlm`；外发公网 LLM 前 scrub 高密级历史（含用户问句） | test_r01_history_sensitive_scrubbed_before_external_llm |
| R-02 | 已修复 | `ratelimit.py` 滑动窗口限流（login/chat/upload/model-test）+ 登录失败锁定 + `auth_audit` 审计表 | test_r02_login_rate_limit_and_lockout |
| R-03 | 已修复 | OAuth state = HMAC 签名 + 一次性 nonce（服务端 pending 记录），回调校验签名/过期/单次使用 | test_r03_oauth_state_signed_single_use |
| R-04 | 已修复 | 仅 reasoning/空流不再当答案，抛错走抽取式回退 | test_r04_reasoning_only_stream_raises |
| R-05 | 已修复 | `config.bootstrap()` 先加载 .env 再解析路径 | test_r05_env_file_loaded_before_paths |
| R-06 | 已修复 | 启动恢复 interrupted + `/api/jobs/{id}/retry` + 退出 shutdown | test_r06_job_recovery_and_retry |
| R-07 | 已修复 | 检索两阶段：轻量 id 索引做 RRF，仅候选回表取内容 | test_r07_hybrid_does_not_full_load |
| R-08 | 已修复 | SEED 默认 0；compose 默认 0；演示走 `npm run seed` | 配置断言 + 文档 |
| R-09 | 已修复 | CI workflow、解析器 fixture 8 例、黄金集评测门禁、前端 node:test 6 例 | test_parsers / test_eval_golden / format.test.mjs |
| R-10 | 已修复 | Lite 锁冲突：显式 milvus 模式 fail-fast 并给出指引；auto 回退并 ERROR 日志 | test_r10_milvus_lock_fail_fast |
| R-11 | 已修复 | 密码 ≥10 位 + 字母数字 + 弱口令表；自助改密；登录/改密审计 | test_r11_r12_password_policy_and_revocation |
| R-12 | 已修复 | token_version 吊销（改密/登出）；前端令牌仅存内存，会话靠 HttpOnly Cookie | 同上 |
| R-13 | 已修复 | 缺省主密钥启动 WARNING；`rotate_master_key()` + `scripts/backup.py` 配套 | test_r13_key_rotation |
| R-14 | 已修复 | 拒绝未实现的 manage 权限（400） | test_r14_manage_permission_rejected |
| R-15 | 已修复 | 入库锁粒度降为 doc_id；工具编译保留全局锁 | test_r15_concurrent_ingest_different_docs |
| R-16 | 已修复 | 上传流式落盘 spool（1MB  chunks）+ 流式 sha256 去重；≤10 文件 / 64MB / 单文件 30MB；失败/去重自动清理 spool | test_r16_streaming_upload_large_file |
| R-17 | 已修复 | documents 与 sessions 均服务端分页（q/page/pageSize/hasMore）；Documents 翻页 UI、会话列表“加载更多”+ 服务端搜索 | test_r17_sessions_pagination_and_search |
| R-18 | 已修复 | FTS 失败记日志 + meta；rebuild-fts 接口与 CLI | 同上 |
| R-19 | 已修复 | cron 支持星期/范围/步长/时区（SYNC_TZ），dom/dow OR 语义 | test_r19_cron_weekday_range_tz |
| R-20 | 已修复 | 流中断发 `error` 事件（partial 标记）+ 落库已生成部分；前端保留 partial | test_r20_stream_error_event_and_partial_persist |
| R-21 | 已修复 | regenerate 复用 SSE 生成器，更新原消息不新增 | test_r21_r22_regenerate_streams_and_feedback_links_log |
| R-22 | 已修复 | query_logs.message_id 外键式关联，feedback 精确回写 | 同上 |
| R-23 | 已修复 | 路由级懒加载；首屏 bundle 257KB→125KB | build 产物对比 |
| R-24 | 已修复 | Cookie Secure 可配；nginx 安全头/CSP/静态缓存/请求 ID 透传 | 配置审查 |
| R-25 | 已修改+CI 门禁 | 非 root（nginx 8080 + /tmp pid）、Milvus 仅 loopback、restart 策略；CI 新增 docker-build + 容器冒烟 job（本机无 docker，由 CI 验证） | .github/workflows/ci.yml docker-build |
| R-26 | 已修复 | 表格按行边界截断保留表头 + 截断说明 | test_r26_table_truncation_keeps_header |
| R-27 | 已修复 | UI tokens 标注“估算” | 前端文案 |
| R-28 | 已修复(诚实化) | 无页概念格式（md/txt/csv/html/docx/xls）不再伪造“第 1 页”：page_count=0、chunk.page=0，UI 显示“无页码”、Prompt 不带页码；PDF/PPTX/图片保留真实页 | test_r28_no_fake_pages_for_pageless_formats |
| R-29 | 已修复 | 模型配置变更审计（actor/before/after，密钥掩码，保留 50 条） | test_r29_model_config_audit |
| R-30 | 已修复 | 出站测试禁止云元数据地址 | test_r30_metadata_url_blocked |
| R-31 | 已修复 | `scripts/backup.py`（SQLite 在线 backup + uploads 打包 + 恢复说明） | 手工演练待做 |
| R-32 | 已修复 | documents.stale 标记重建失败保留旧索引；UI“索引过期”徽章 | test_r32_stale_flag_on_reindex_failure |
| R-33 | 已修复 | 删除死代码 Chat.vue | build |
| R-34 | 已修复 | 删除 nav.js / store.route / store.param / updateRouteCompat；视图改用 useRouter/useRoute 显式路由 | build + 代码审查 |
| R-35 | 已修复 | 不再写入 vector_id（hash() 非确定） | 代码审查 |
| R-36 | 已修复 | seed.wipe 补清 chunks_fts/ingest_jobs/message_feedback | 代码审查 |
| R-37 | 已修复 | legacy 上传改关键字参数 | 代码审查 |
| R-38 | 已修复 | 凭证解密失败暴露 credentials_error 字段 | 代码审查 |
| R-39 | 已修复 | 多启用同源时要求显式 source_id | test_r39_import_url_requires_explicit_source_when_ambiguous |
| R-40 | 已修复 | 版本统一 3.0.0；requirements-dev 拆分；setup/CI 对应更新 | 构建/CI |
| R-41 | 部分 | styles.css 拆为 9 个按 cascade 顺序 @import 的模块（字节总量不变 71.2KB）；大组件拆分待办（需浏览器视觉回归） | build 产物比对 |
| R-42 | 已修复 | X-Request-Id middleware + nginx 透传 | test_r17_r18_r42_pagination_rebuild_request_id |
| R-43 | 暂缓 | 独立 Git 仓库属环境决策，未代为初始化 | — |
| R-44 | 已修复 | 生产就绪体检：`readiness.py` + `/api/admin/readiness` + 总览看板体检卡 + 启动 WARN/FAIL 日志 | test_r44_readiness_endpoint |
| R-45 | 已修复 | 上传按 content_hash 去重（同库同内容跳过并提示）；入库自动写 hash；`scripts/backfill_hashes.py` 补历史 | test_r45_upload_dedup_by_content_hash |
| R-46 | 已修复 | legacy `.xls` 用 xlrd 解析；`.doc` 校验 OLE 魔数 + textutil/antiword/LibreOffice 回退 + 可读错误 | test_r46_legacy_xls_parsed / test_r46_legacy_doc_clear_error |
| R-47 | 已修复 | 文档重命名 / 跨库移动 API + UI；FTS 与向量归属同步；禁止改扩展名 | test_r47_rename_and_move_document |
| R-48 | 已修复 | `scripts/restore.py` 恢复演练；`LOG_RETENTION_DAYS` + 每日 purge + CLI；`MEMORY_TURNS` 可配 | test_r48_restore_script_roundtrip / test_r48_memory_turns_config |
| R-49 | 已修复 | 问答日志 CSV 导出（含拒答/反馈列）+ 日志页导出按钮 | test_r49_logs_export_and_purge |
| R-50 | 已修复 | `/api/metrics` Prometheus 指标 + health 深度检查（db/fts/vector/embedding/uploads）+ 请求计数 | test_r50_metrics_and_health_checks |
| R-51 | 已修复 | 空知识库时员工端显示“联系管理员入库”引导，不再展示误导性推荐问题 | 前端逻辑 + build |
| R-52 | 已修复 | 限流/锁定计数落 SQLite（`RATELIMIT_BACKEND=sqlite` 默认），单节点多 worker 共享；memory 可选；多节点需换 Redis 实现 | test_r52_ratelimit_backends |
| R-53 | 已修复 | 定时同步 leader 选举（SQLite 心跳锁，TTL 60s）：多 worker 只有一个实例跑调度，过期可接管 | test_r53_scheduler_leader_single_holder |
| R-54 | 已修复 | `scripts/loadtest.py` 只读压测 + §14 容量基线与部署形态指南 | 实测基线见 §14 |
| R-56 | 已修复 | DeepResearch 研究循环 `research.py`：Plan→Search→Reflect→Synthesize 异步状态机，轮数/查询数/墙钟预算护栏，密级外发保护，无 LLM 降级多路检索 | tests/test_research.py（12 用例） |
| R-57 | 已修复 | `/api/research` SSE 端点 + 独立限流（10 次/时/用户）+ 研究过程落库可回放 + 中断/异常部分落库 | test_research_api_sse_persistence_and_logs |
| R-58 | 已修复 | `llm.complete()` 非流式补全（规划/评估 JSON），usage 多次调用累计；规划/评估失败自动启发式回退 | test_research_llm_plan_reflect_and_report |
| R-59 | 已修复 | 前端深度研究模式开关 + ResearchTrail 过程可视化（子问题覆盖/轮次/缺口）+ 历史回放 + 日志深度研究标记 | frontend/tests/research.test.mjs（7 用例）+ build |
| R-60 | 已修复 | 研究消息禁止普通重新生成（API 400 + 前端隐藏按钮）；引用越界清洗共享 `agent.sanitize_citations` | test_research_api_sse_persistence_and_logs |
| R-61 | 已修复 | QA 切分策略：问/答标记 + 问题/答案表格提取 QA 对，原子保护不拆散；**按问题向量化、FTS 含问+答、证据注入完整问答**（对标 FastGPT）；无 QA 对自动回退 structure 并标注 | test_extract_qa_pairs_* / test_ingest_qa_* |
| R-62 | 已修复 | 父子分段：~1200 字父块存上下文（不建向量/FTS、不参与检索），~320 字子块检索，命中返回父块（≤2400 字，对标 Dify）；父块编辑不重嵌 | test_ingest_parent_child_and_recall_expansion / test_chunk_edit_parent_and_qa |
| R-63 | 已修复 | per-KB 检索配置（mode/topK/minScore/rrfK/rerank）：PATCH 校验、单库作用域生效、显式参数覆盖、多库用全局默认；知识库管理页配置表单 | test_kb_retrieval_config_validation / test_kb_config_applies_and_overrides |
| R-64 | 已修复 | 问答/研究/检索调试统一有效 topK 解析（请求 > KB 配置 > 默认 8），候选池按有效值放大；聊天页参考数默认「跟随配置」 | test_chat_follows_kb_topk |
| R-65 | 已修复 | 检索调试页「跟随知识库配置」开关 + 生效配置展示 + RRF-K 动态公式 | build + Vite 编译检查 |
| R-66 | 已修复 | 重向量化跳过父块、QA 按问题文本；Chunk 页 QA/父块/子块徽章；QA 编辑同步更新问题与向量 | test_reembed_skips_parents_and_uses_qa_question |
| R-67 | 已修复 | 召回测试集：per-KB 用例 CRUD（期望文档/Chunk/关键词，至少一项），批量运行→命中率报表+运行历史；运行跟随 KB 检索配置 | test_recall_case_crud_and_validation / test_recall_run_hit_rate_and_history |
| R-68 | 已修复 | 赞踩纠正回流：管理员纠正回答，可选沉淀为 QA 知识（`ingest.append_qa_chunk` + 每库「人工纠正问答」虚拟文档）；日志带已纠正标记与纠正内容 | test_correction_flow_adds_qa_knowledge / test_correction_requires_admin |
| R-69 | 已修复 | 文档标签/元数据：PATCH 校验（≤20 标签、≤20 键标量值）、检索 tags 过滤（索引+FTS 下推，AND 语义）、聊天/研究/检索调试透传 | test_document_tags_validation_and_filter |
| R-70 | 已修复 | 召回测试管理页 `/admin/recall-tests`：用例管理+命中率看板+历史回放；日志详情「加入召回测试」跳转预填 | build + Vite 编译检查 |
| R-71 | 已修复 | 日志详情纠正表单+已纠正展示；文档编辑弹窗标签编辑+列表标签徽章；检索调试标签过滤；重建索引弹窗补 QA/父子策略 | build + Vite 编译检查 |
| R-72 | 已修复 | append_qa_chunk 虚拟文档补 kb_id 归属（测试发现：漏写导致纠正知识不可检索） | test_correction_flow_adds_qa_knowledge |
| R-73 | 已修复 | 来源命中词高亮：检索 terms 随 sources/done 事件透传并落 meta.highlightTerms，参考来源面板按词高亮 | test_highlight_terms_in_meta |
| R-74 | 已修复 | 追问建议：LLM 回答后生成 3 条自包含追问（parse_suggestions 容错解析），SSE suggestions 事件+落库+可点击 chips；CHAT_SUGGESTIONS 开关+20s 超时，失败不影响主回答 | test_parse_suggestions_robust / test_chat_suggestions_event_and_persistence |
| R-75 | 已修复 | KB 级兜底话术（fallback_text ≤500 字）证据不足时启用；QA 直接回复（qaDirectReply：高置信 QA 命中直返标准答案绕过 LLM）；修复非 LLM 分支 generator 被覆写为 extractive | test_kb_fallback_text / test_qa_direct_reply_bypasses_llm |
| R-76 | 已修复 | `/api/admin/audit` 安全审计列表（事件过滤+分页）+ 日志页「登录审计」tab | test_audit_endpoint |
| R-77 | 已修复 | `/api/admin/usage` 用量看板（按日问题量/拒答率/耗时/tokens + 按用户聚合 + USAGE_PRICE_PER_1K 成本估算）+ 日志页「用量统计」tab | test_usage_endpoint |
| R-78 | 已修复 | KB 编辑页 QA 直接回复开关+兜底话术；聊天页追问 chips + QA 直接回复标记 | build + Vite 编译检查 |
| R-79 | 已修复 | 切分边界视图 API + 前端：按原文顺序展示全部块（含停用/父块），类型徽章/章节/token；列表/边界双视图切换 | test_boundary_view + build |
| R-80 | 已修复 | Chunk 拆分：句末边界吸附（at 偏移），两部分各 ≥8 字，双块重建向量+FTS，idx 重编号，子块拆分保留 parent_id；QA/父块/表格禁止 | test_split_reindexes_and_searchable / test_split_forbidden_types / test_split_child_keeps_parent |
| R-81 | 已修复 | 相邻 Chunk 合并：同文档+相邻+同父块校验，内容拼接重建索引，后块从向量库删除；非相邻/跨文档/跨父块拒绝 | test_merge_adjacent_and_validation / test_merge_non_adjacent_rejected |
| R-82 | 已修复 | 移动边界：双向文本移动，优先吸附句末边界，移动后两块各 ≥8 字，双块重嵌 | test_move_boundary_both_directions |
| R-83 | 已修复 | 干预操作留痕 ingest_events（chunk_edit）；前端拆分句选/合并预览/移动方向字数弹窗；Vite 守护循环防退出 | build + Vite 编译检查 |
| R-84 | 已修复 | api_keys 表 + Key 生命周期：SHA-256 哈希存储、明文仅创建/轮换返回一次、掩码展示、启用/停用/过期、轮换、删除；管理操作入安全审计 | test_key_lifecycle_and_masking / test_key_validation |
| R-85 | 已修复 | 开放 API `/api/v1/retrieval|chat|kbs|documents`：Bearer rk-…（或 X-API-Key）鉴权、scope（retrieval/chat/read）+ KB 授权（空=公共库，显式=精确）、每 Key 限流、问答同步返回带来源答案并落 query_logs（user_id=apikey:…） | test_scope_and_kb_enforcement / test_open_chat_sync_and_logging / test_open_api_rate_limit |
| R-86 | 已修复 | 开放 API 鉴权失败路径：缺失/非法/不存在/停用/过期 401，越权 scope/KB 403；管理端点仅 admin | test_open_api_auth_failures / test_key_admin_requires_admin |
| R-87 | 已修复 | 开放 API 管理页 `/admin/api-keys`：Key 表格/创建编辑弹窗/一次性密钥展示复制/轮换停用删除 + curl 集成示例 + OpenAPI 文档入口；审计页 Key 事件标签 | build + Vite 编译检查 |
| R-88 | 已修复 | Vite 反复退出根因修复：Vite `setupSIGTERMListener` 在 `CI !== "true"` 时绑定 stdin end→退出；`scripts/dev.mjs` 前端子进程固定 `CI=true`（注意必须是字符串 true，CI=1 无效）；后台运行另需 node 绝对路径 | 实测存活 + dev.mjs 固化 |
| R-89 | 已修复 | 侧边栏紧凑化重构：brand/nav/status 全面瘦身、nav flex+滚动、链路状态默认折叠可展开、员工问答页分隔线；13 个入口 720p 高度全部可见（此前新功能入口被截断隐藏） | 真实浏览器走查发现 + build + 尺寸核算 |
| R-90 | 已修复 | 页头瘦身（h1 38→27px、padding 25→20），操作区不再挤压换行（召回测试等页） | 真实浏览器走查发现 + build |
| R-91 | 已修复 | 文档表格操作列改图标按钮（检索/编辑/重建/删除+tooltip），修复右侧裁切；体检卡长文本 overflow-wrap；API Key 表 min-width 980→860 | 真实浏览器走查发现 + build |
| R-92 | 已修复 | 用量统计按用户 tokens 改经会话归属聚合（开放 API 日志无 message_id 导致漏计）；dev.mjs 前端子进程 CI=true 防 Vite stdin 退出 | test_usage_endpoint + 实测 |
| R-93 | 已修复 | 单容器交付：FastAPI 托管前端构建产物（/assets 静态挂载 + 404 中间件 SPA fallback，保留 /api、/docs 路由语义与动态路由优先级），同源免 CORS；`npm run build` 后仅跑后端即可访问完整应用 | tests/test_spa.py（2 用例，全量 117 通过） |
| R-94 | 已修复 | 「Quiet Indigo」设计系统高级化：靛蓝主色/发丝边框/分层微阴影/14px 圆角体系；胶囊徽章、 uppercase 表头、tabular 数字；导航 active 指示条、按钮 hover-lift/press、skeleton shimmer、页面 fade-rise；⌘K 命令面板（分组搜索+键盘导航）；emoji 反馈改线性图标；窄屏图标模式隐藏 ⌘K 按钮 | 真实浏览器宽屏+窄屏截图验证 + build + 117/13 测试 |

### 真实客户交付补充评审（2026-12-16 第二轮）

面向“真实客户、真实业务”的视角，除工程问题外补齐了以下**业务可用性**缺口（R-44 ~ R-51，均已修复并回归）：

1. **交付体检**：客户环境是否真的可交付（真实 Embedding/LLM/密钥/CORS/HTTPS/保留期/向量部署形态）过去只能靠人肉检查；现在有 readiness 体检 + 看板卡片 + 启动告警。
2. **知识重复**：重复上传同一文件会产生重复知识、重复引用；现在同库同内容自动去重并提示已入库版本。
3. **历史文件格式**：真实企业大量 `.xls` / `.doc`；过去 `.xls` 直接解析失败、`.doc` 报错含糊；现在 xlrd 支持 `.xls`，`.doc` 走 OLE 校验 + 系统转换器回退。
4. **知识治理**：文档不能重命名/跨库移动，业务重组只能删了重传；现在支持移动并同步索引归属。
5. **合规与运维**：日志无法导出、无保留期、无恢复手段；现在 CSV 导出 + 保留期 purge + restore 脚本 + 备份脚本闭环。
6. **可观测性**：无 metrics、health 只看表面；现在 Prometheus 指标 + 依赖深度检查。
7. **空库体验**：空知识库时员工端不再展示会失败的推荐问题，改为明确引导。

### 仍待办（建议下一迭代）

1. R-25 docker 构建由 CI docker-build job 验证（本机无 docker）；首次 CI 运行后确认。
2. R-41 大组件拆分（EmployeeChat/ModelConfig）需浏览器视觉回归配合；R-43 独立仓库属环境决策。
3. 多节点部署：需先把 SQLite 迁到 Postgres（R-55 待办），限流换 Redis；当前官方支持形态为**单节点多 worker**。
4. 浏览器自动化（ego-browser）本机不可用期间，CSS 拆分/路由重构以 build + 字节比对 + 代码审查验证；恢复后补视觉回归。


---

## 13. 真实客户交付清单（Handover Checklist）

交付前按顺序执行；每项给出验收方式。

| # | 事项 | 操作 | 验收 |
| --- | --- | --- | --- |
| 1 | 独立仓库与版本 | 初始化 Git、打 tag、CHANGELOG（R-43） | `git log` 有基线 |
| 2 |  secrets 外置 | `AUTH_SECRET`、`APP_SECRET_KEY` 由环境/KMS 注入；轮换用 `rotate_master_key` | readiness 两项 ok |
| 3 | 真实模型 | 模型配置页接入生产 LLM + Embedding（+Reranker）；保存后等待向量重建完成 | readiness llm/embedding ok；重建进度 100% |
| 4 | 部署形态 | 多 worker/多副本 → 远程 Milvus；单节点可用 Lite；HTTPS + `COOKIE_SECURE=1`；CORS 白名单 | readiness vector/cookie/cors ok |
| 5 | 数据初始化 | `SEED=0`；上传业务文档或配置数据源同步；`backfill_hashes.py`（历史库） | readiness data ok；无演示文档 |
| 6 | 权限与账号 | 建管理员/成员；按部门建知识库并授权；L3/L4 关闭外发 | 成员越权用例 403 |
| 7 | 合规 | `LOG_RETENTION_DAYS` 按合规设置；日志导出演练；备份+恢复演练（`scripts/backup.py` / `restore.py`） | 恢复后问答正常 |
| 8 | 观测 |  scrape `/api/metrics`；health 接入监控告警；日志接集中收集 | 指标可查 |
| 9 | 质量门禁 | 用客户语料跑 `tests/test_eval_golden.py` 模式建黄金集；调参必须附评测 diff | precision/recall 达标 |
| 10 | 培训与文档 | 交付 README + 本文 + 管理员操作手册（上传/移动/重建/授权/模型配置/导出） | 客户管理员可独立完成入库 |
| 11 | 限流与配额 | 按客户规模调整 `ratelimit` 常量；单节点多 worker 用默认 sqlite 后端；多节点换 Redis 实现 | 压测 429 生效 |
| 12 | 遗留格式 | 确认客户 `.doc/.xls` 样本可解析；服务器装 LibreOffice 可选增强 | 样本入库 ready |

**交付红线（readiness fail 必须清零）**：LLM 未启用、Embedding 仍为 hash、CORS 通配符、FTS 不可用。


---

## 14. 部署形态与容量基线（R-54）

### 14.1 官方支持形态

| 形态 | 向量库 | worker | 限流 | 调度 | 适用 |
| --- | --- | --- | --- | --- | --- |
| 单机单 worker（默认/Docker） | Milvus Lite 或远程 | 1 | sqlite/memory 均可 | 单实例 | 演示、≤50 并发用户 |
| 单机多 worker | **必须远程 Milvus**（Lite 文件锁单进程） | N | sqlite（共享计数） | leader 选举自动单实例 | 生产推荐 |
| 多节点 | 远程 Milvus + **Postgres（待 R-55）** | 每节点 N | Redis（待办） | leader 选举可跨节点（共享 DB 后） | 暂不支持 |

多 worker 启动示例（远程 Milvus）：

```bash
MILVUS_URI=http://milvus.internal:19530 \
AUTH_SECRET=<同值> APP_SECRET_KEY=<同值> RATELIMIT_BACKEND=sqlite SEED=0 \
backend/.venv/bin/python -m uvicorn app.main:app --app-dir backend --host 0.0.0.0 --port 8787 --workers 4
```

要点：
- `AUTH_SECRET`/`APP_SECRET_KEY` 所有 worker 同值，否则令牌/凭证互不认。
- 调度器 leader 心跳 60s；worker 崩溃后其它 worker 自动接管定时同步。
- 上传/问答限流计数在 SQLite，worker 间共享；登录锁定 likewise。
- HTTPS 终结在 nginx/网关；`COOKIE_SECURE=1`、CORS 白名单、安全头见 docker/nginx.conf。

### 14.2 实测容量基线（2026-12-16，本机单 worker，Milvus Lite，155 chunks，hash 向量）

`scripts/loadtest.py`（只读 /api/retrieval，不触发 LLM）：

| 并发 | 成功 | 错误 | QPS | P50 | P95 |
| --- | --- | --- | --- | --- | --- |
| 1 | 40 | 0 | 38.8 | 10.7ms | 13.5ms |
| 4 | 40 | 0 | 99.2 | 37.4ms | 71.6ms |
| 8 | 40 | 0 | 94.5 | 82.9ms | 107.3ms |
| 16 | 40 | 0 | 87.4 | 168.6ms | 232.8ms |

解读与 sizing：
- 单 worker 检索吞吐饱和点 ≈ **95~100 QPS**；P95 < 150ms 建议并发 ≤ 8/worker。
- 估算 worker 数：`workers ≈ 目标检索QPS / 90`，再留 30% 余量；LLM 流式为 IO 密集，另按模型并发配额评估。
- 换真实 Embedding 后每次检索多一次远程 embed 调用（+10~80ms），基线需重测；Reranker 再 +一次调用。
- 语料增长影响：R-07 已改为候选回表，但 BM25 FTS 与向量召回仍随语料线性变慢；>10 万 chunk 建议远程 Milvus + 独立检索压测。
- 重跑基线：`backend/.venv/bin/python scripts/loadtest.py --password <admin密码> --levels 1,4,8,16 --n 60`。

### 14.3 运维 runbook 指针

- 备份/恢复：`scripts/backup.py` / `scripts/restore.py`（§5.6、R-31/R-48）
- 索引修复：`POST /api/admin/rebuild-fts`、`python -m app.rebuild_fts`
- 向量重建：模型配置页保存 Embedding 变更自动触发；中断后启动自愈
- 日志合规：`LOG_RETENTION_DAYS` + `/api/logs/export` + `python -m app.purge_logs`
- 体检：`/api/admin/readiness`（交付红线 fail 必须清零）
- 观测：`/api/metrics` + `/api/health.checks` + X-Request-Id


---

## 15. DeepResearch / Agentic RAG（G-11，2026-12-17）

### 15.1 定位与链路

问答模式（`/api/chat`）是 LangGraph 静态图 `understand → retrieve → prefetch → compose`，一轮检索直接作答。
**深度研究模式（`/api/research`）** 面向复杂/对比/清单类问题，采用异步生成器驱动的显式 Agent 状态机（需要在检索过程中向前端推送阶段事件，故未用 `graph.invoke`）：

```
理解问题(指代补全) → Plan 拆解子问题(LLM/启发式)
   → [Search 多路混合检索 → Reflect 评估覆盖/生成补检] × ≤N 轮
   → 聚合去重证据池 → Synthesize 报告级回答(LLM 流式/本地抽取)
```

- 每个子问题独立走 `retrieval.search` + `agent._select_evidence`（与问答同一套噪声过滤）。
- 证据池按 chunkId 去重，保留最高 rerankScore；跨子问题共享，报告引用全局编号。
- Reflect 优先 LLM（输出 covered/gaps/nextQueries JSON），失败或密级受限时回退启发式（关键词变体补检）。
- 全部子问题覆盖即提前收敛；预算耗尽也强制收敛生成报告（缺口在报告中明示）。

### 15.2 护栏与安全

| 护栏 | 配置 | 默认 |
| --- | --- | --- |
| 最大轮数 | `RESEARCH_MAX_ROUNDS` | 3（请求 maxRounds 被钳制到该上限） |
| 最大子问题数 | `RESEARCH_MAX_SUBQUESTIONS` | 5 |
| 全程检索次数 | `RESEARCH_MAX_QUERIES` | 12 |
| 墙钟预算 | `RESEARCH_TIME_BUDGET_S` | 180s |
| 规划/评估单次 LLM 超时 | `RESEARCH_STEP_TIMEOUT_S` | 45s |
| 功能开关 | `RESEARCH_ENABLED` | 1 |
| 限流 | `ratelimit.RESEARCH_RATE/WINDOW` | 10 次 / 3600s / 用户 |

安全复用问答链路：命中 L3/L4 或禁止外发证据时，**评估与报告生成不向外部 LLM 发送原文**（规划阶段只含用户问题），降级本地抽取报告并附安全提示；引用越界编号统一清洗。

### 15.3 SSE 事件

`session` → `trace`* → `research_plan` → (`research_round` → `research_reflection`)* → `sources` → `delta`* → `done`（含 `research` 全过程）；异常 `error`。
研究过程（subQuestions/rounds/reflections/stats/degraded）随消息 meta 落库，历史会话可回放；`query_logs.research=1` 标记，日志页与 CSV 导出可见。中断/异常时已完成部分也会落库（`research.partial=true`）。

### 15.4 降级矩阵

| 场景 | 行为 |
| --- | --- |
| 未配置 LLM | 启发式拆解 + 多路检索 + 本地抽取报告，`degraded=no_llm` 明示 |
| LLM 规划/评估失败 | 对应节点启发式回退，循环继续 |
| 报告 LLM 失败（无输出） | 本地抽取报告回退 |
| 报告 LLM 流中断（有部分输出） | 保留已生成内容 + 中断提示 |
| 机密证据 + 公网 LLM | 跳过外部评估/生成，本地安全报告，`degraded=sensitive_blocked` |

### 15.5 前端

- 聊天输入框「深度研究」开关（`researchMode`），阶段条变为 规划拆解/多轮检索/评估补检/生成报告。
- `ResearchTrail.vue`：子问题覆盖状态（待检索/检索中/已覆盖/有缺口）、轮次查询明细、缺口原因、降级说明；流式中展开、完成折叠可展开。
- 纯函数 reducer `lib/research.js`（事件折叠/阶段推导/摘要）由 node --test 覆盖。
- 研究消息隐藏「重新生成」（后端同样 400 拦截），避免普通问答覆盖研究报告。

### 15.6 验证与已知边界

- 后端 `tests/test_research.py` 12 用例（解析/规划/循环预算/补检/密级/引用重映射/API 端到端/限流）；前端 7 用例；全量回归 80 + 13 通过。
- 边界：研究模式暂不支持 regenerate；`maxRounds` 上限受服务端配置钳制；报告上下文预算复用 `LLM_CONTEXT_CHARS`；未做浏览器视觉回归（ego-browser 不可用，以 build + Vite 编译检查 + 代码走查代替）。
- 下一步（知识库改造批次）：G-04 per-KB 检索配置 + 召回测试、G-05 QA/父子分段、G-06 元数据过滤、G-07 切分可视化干预（对标 RAGFlow/FastGPT/MaxKB）。


---

## 16. 知识库本体改造：QA / 父子分段 + per-KB 检索配置（G-05 / G-04，2026-12-17）

### 16.1 切分策略全景（7 种）

| 策略 | 说明 | 适用 |
| --- | --- | --- |
| auto | 表格≥2 → table，否则 structure | 默认 |
| structure / semantic / sliding / table | 原有策略不变 | — |
| **qa** | 提取 QA 对，每对一块（protected） | FAQ、制度问答、Excel/CSV 问答表 |
| **parent_child** | 父块 ~1200 字 + 子块 ~320 字（overlap 40） | 长制度/手册，需要上下文完整性 |

### 16.2 QA 分段（对标 FastGPT QA 拆分）

- 提取来源：① Markdown 表格含「问题/问/question/q」+「答案/答/回答/回复/answer/a」列（CSV/XLSX 入库已转 Markdown 表格，天然支持）；② 文本 `问：…答：…` / `Q: … A: …`（支持 Markdown 加粗、跨行）。去重、长度过滤。
- 索引设计（单向量模型下的折中，文档明示）：**向量 = 问题文本**（语义匹配问法），**FTS = 问+答全文**（字段名/数值词可命中），**证据注入 = 完整问答**。FastGPT 的问/答双向量未实现（后续可选）。
- 无 QA 对 → 自动回退 structure，`meta.strategyFallback` 标注；`meta.qaPairs` 记录对数。
- Chunk 编辑：改内容会重解析首行「问：」更新 `qa_question` 并按新问题重嵌。

### 16.3 父子分段（对标 Dify parent-child recall）

- 父块：按 section 内块边界聚合 ≤1200 字（表格独立成父）；`chunk_type='parent'`，**vector NULL、无 FTS 行、`load_chunk_index` 排除**。
- 子块：对每个父块的内容跑 `chunk_section(strategy="child")`（320 字/overlap 40），`parent_id` 指向父块；正常向量+FTS。
- 检索：子块命中 → `retrieval.search` 用父块内容替换 hit.content（≤2400 字截断提示），保留 `childContent`/`parentId`/子块分数。证据选择与引用编号不受影响。
- 运维：父块可编辑（只改上下文，不重嵌）；删除父块后子块仍可检索（扩展自动跳过缺失父块）；重向量化/重建索引跳过父块。`meta.parentChunks` 记录父块数。

### 16.4 per-KB 检索配置（对标 FastGPT 参数面板）

`knowledge_bases.retrieval_config` JSON：

| 字段 | 范围 | 默认 | 说明 |
| --- | --- | --- | --- |
| mode | hybrid/vector/bm25 | hybrid | 检索模式 |
| topK | 1~12 | 8 | 最终证据条数上限 |
| minScore | 0~1 | 0 | **相对融合分**阈值（Top1=1.0），低于则过滤 |
| rrfK | 10~200 | 60 | RRF 常数 |
| rerank | true/false/null | null | null=跟随全局；false=该库关闭；true 仍需全局已配置 |

生效规则（`retrieval.resolve_kb_retrieval_config`）：
- **单库作用域**（kbIds 单库，或 docIds 同属一库）→ 该库配置生效；**多库/未指定 → 全局默认**（避免跨库参数歧义）。
- 优先级：**请求显式参数 > KB 配置 > 全局默认**。聊天/研究默认不传 topK/mode（前端「跟随配置」）；检索调试页默认显式传参，可开「跟随知识库配置」验证。
- Agent 候选池按**有效 topK** 放大（×3，24~40），避免候选放大绕过 KB topK（R-64）。
- 管理入口：知识库管理 → 编辑 → 「检索配置」；`PATCH /api/kbs/{id}` `retrievalConfig` 非法值 400。

### 16.5 验证与边界

- 新增 `tests/test_kb_upgrade.py` 9 用例；全量回归 **89 通过**；前端 13 通过、build 通过；线上迁移（chunks.parent_id/qa_question、kb.retrieval_config）与 Vite 编译冒烟通过。
- 边界：QA 单向量为问题文本（答案语义召回靠 FTS）；父块大小/截断为固定常量（未做 per-KB 可配）；**G-04 剩余**：召回测试集 UI + 赞踩纠正回流（下一批）；G-06 元数据/标签、G-07 切分可视化干预未开始。


---

## 17. 调优闭环与知识治理：召回测试 / 纠正回流 / 标签过滤（G-04 / G-06，2026-12-17）

### 17.1 召回测试集（对标 Dify 召回测试面板）

- 数据：`recall_tests`（kb_id/query/expected_doc_id/expected_chunk_id/expected_terms/note）、`recall_runs`（total/hit_count/hit_rate/results JSON）。
- API（均 admin）：`GET/POST /api/kbs/{kb}/recall-tests`、`PATCH/DELETE /api/recall-tests/{id}`、`POST /api/kbs/{kb}/recall-tests/run`（可传 ids 子集）、`GET /api/kbs/{kb}/recall-runs`、`GET /api/recall-runs/{id}`。
- 命中判定：期望文档=任一命中 docId 匹配；期望 Chunk=任一命中 chunkId 匹配；期望关键词=**全部**出现在命中内容并集；多项期望需同时满足。用例至少一项期望（400 拦截）。
- 运行使用 `retrieval.search(query, kb_ids=[kb])` → **自动跟随该库检索配置**（模式/topK/阈值/RRF-K/重排），调参后重跑即可对比命中率。
- 前端：`/admin/recall-tests` 用例表 + 运行命中率看板（红黄绿）+ 逐用例 checks/topHits + 历史运行回放；问答日志详情「加入召回测试」跳转预填问题。

### 17.2 赞踩纠正回流（对标 FastGPT 反馈→数据集修正）

- 员工 👎 → 管理员在问答日志详情「纠正回答」：填写正确答案，可勾选「同时沉淀为 QA 知识」。
- `POST /api/messages/{id}/correction`（admin）：落 `answer_corrections`；addToKb 时 `ingest.append_qa_chunk(kb_id, question, answer)` —— 每个 KB 一个 `source_type='correction'` 的虚拟文档「人工纠正问答.md」，追加 QA 块（问题向量化+FTS 全文），后续问答即可检索到纠正知识。
- 日志列表/详情显示「已纠正」徽章与纠正内容；纠正为管理员审核制（企业治理友好），不做自动覆写。

### 17.3 文档标签 / 元数据（对标 Dify 元数据过滤 / MaxKB 标签）

- `documents.tags`（JSON 数组 ≤20 个，单个 1~20 字）、`documents.metadata`（JSON 对象 ≤20 键，标量值 ≤200 字），`PATCH /api/documents/{id}` 校验写入。
- 检索过滤：`retrieval.search(..., tags=[...])` —— 轻量索引与 FTS WHERE 均下推 `d.tags LIKE '%"tag"%'`，多标签 **AND** 语义；向量候选经 id_set 二次过滤。聊天/研究/检索调试 API 均支持 `tags` 透传。
- UI：文档编辑弹窗标签输入 + 列表/卡片标签徽章；检索调试页标签过滤输入框。员工端标签选择 UI 未做（API 已就绪）。

### 17.4 验证与边界

- 新增 `tests/test_tuning_loop.py` 5 用例；全量回归 **94 通过**；前端 13 通过、build 通过；线上迁移（3 新表 + documents 2 列）、新路由与 Vite 编译冒烟通过。
- 测试环境注意：hash 向量为伪随机语义，召回命中率用例需将 KB 配置设为 bm25 模式保证确定性（用例已内置并顺带验证配置跟随）。
- 边界：期望 Chunk 选择 UI 未暴露（API 支持）；员工端「管理员已纠正」提示未做；**G-07 切分可视化干预**为下一批（需浏览器视觉回归）。


---

## 18. 问答体验与运营可见性（G-09 / G-08，2026-12-17）

### 18.1 来源命中词高亮（G-09）

`retrieval.search` 已返回过滤后的查询词 `terms`；聊天 sources/done 事件透传，`persist_turn` 落 `meta.highlightTerms`（≤12 词）。员工端参考来源面板 `renderSnippet(snippet, terms, …)` 按词高亮；深度研究在 prepared 阶段由 rewrittenQuery 计算 terms。历史会话回放同样高亮。

### 18.2 追问建议（G-09，对标 Dify/FastGPT）

- 主回答完成后（仅 `generator=llm` 且有来源），`llm.suggest_followups` 以问题+回答摘要+命中文档名为上下文生成 3 条自包含追问；`parse_suggestions` 容忍代码围栏/前后缀/编号/字典包装，去重限长。
- 护栏：`CHAT_SUGGESTIONS`（默认开）、`SUGGESTIONS_TIMEOUT_S=20`；失败/超时静默降级为空，不影响主回答与落库。
- SSE `suggestions` 事件 + done/meta 持久化；前端回答下方「继续追问」chips，点击填入输入框。机密证据走本地回答时不生成（不外发）。

### 18.3 兜底话术与 QA 直接回复（G-09，对标 MaxKB 命中处理模式）

- `knowledge_bases.fallback_text`（≤500 字，KB 编辑页可配）：单库作用域证据不足时用自定义话术替代系统默认拒答引导；trace 标注。
- `retrieval_config.qaDirectReply=true`：首选证据为 QA 块且加权关键词覆盖 ≥0.5 时，直接返回「答：」部分 + [1] 引用，`generator=qa_direct`，**不调用 LLM**（更快、更稳、零幻觉）；置信度 0.9。
- 修复：`_answer_events` 非 LLM 流式分支原先无条件 `generator="extractive"`，会覆写 qa_direct 标记（R-75）。

### 18.4 审计与用量 UI（G-08）

- `GET /api/admin/audit`：auth_audit（login_success/failed/locked/disabled、logout、password_changed/failed）分页+事件过滤；日志页「登录审计」tab 带事件徽章。
- `GET /api/admin/usage?days=7|30|90`：按日 问题量/拒答数/拒答率/平均耗时/tokens（messages.meta.usage json_extract 聚合）+ 按用户 Top20 + 总计；成本估算 `USAGE_PRICE_PER_1K`（0=未配置显示「未配置单价」）。日志页「用量统计」tab。

### 18.5 验证与边界

- 新增 `tests/test_experience_ops.py` 7 用例；全量回归 **101 通过**；前端 13 通过、build 通过；线上 fallback_text 迁移、audit/usage 路由、Vite 编译冒烟通过。
- 边界：追问建议仅 LLM 模式（本地抽取/研究模式不生成）；员工端「管理员已纠正」提示仍未做；用量成本需配置单价；审计暂无导出（CSV 导出覆盖问答日志）。


---

## 19. 切分可视化干预（G-07，2026-12-17，对标 RAGFlow 切片手动调整）

### 19.1 边界视图

`GET /api/chunks/boundary-view?doc={id}`（admin）：按 idx 顺序返回文档全部块（含停用/父块）的完整内容、类型、章节、token。前端 Chunk 页「列表 / 边界视图」切换：每块一个色条段（父块/停用灰显），块间边界线上挂「合并 / 移动边界」操作，块头挂「拆分」。

> 语义说明：边界视图按**当前 Chunk 内容顺序**重建文档视图（非重新解析源文件），展示的是"当前切分状态"，与干预操作对象一致；start/end_offset 为入库时的近似偏移，不参与干预计算。

### 19.2 干预操作与约束

| 操作 | API | 约束 |
| --- | --- | --- |
| 拆分 | `POST /api/chunks/{id}/split {at}` | at 吸附到 ≤at 的最近句末（。！？；\n）；两部分各 ≥8 字；仅 text/code（含子块）；子块拆分保留 parent_id |
| 合并 | `POST /api/chunks/merge {ids:[a,b]}` | 同文档、idx 相邻、同 parent_id；仅 text/code；结果 type=text，protected 取或 |
| 移动边界 | `POST /api/chunks/move-boundary {leftId,rightId,moveChars}` | 正=左→右、负=右→左；优先吸附句末（无边界按字数）；移动后两块各 ≥8 字 |

禁止类型：**QA（原子）/ 父块（上下文）/ 表格（结构保护）**——400 明确提示，可直接编辑内容替代。

### 19.3 索引一致性

每次干预：变更块重嵌（provider.embed）→ chunks.vector/tokens/keywords 更新 → FTS 删旧插新 → 向量库 upsert/rebuild_doc（合并额外 delete 后块）→ idx 全量重编号 → documents.chunk_count/token_count 重算 → `ingest_events` 记 `chunk_edit` 事件。检索/问答/研究立即使用新切分。

### 19.4 前端交互

拆分弹窗：内容按句渲染为可点击 span，选中句即拆分点（高亮左半），显示左右字数；合并弹窗：拼接预览；移动弹窗：方向选择 + 字数输入 + 当前字数提示。操作后自动刷新边界视图与列表。

### 19.5 验证与边界

- 新增 `tests/test_chunk_intervention.py` 7 用例；全量回归 **108 通过**；前端 13 通过、build 通过；线上路由与 Vite 编译冒烟通过。
- 边界：无拖拽式边界调整（弹窗字数式）；表格/QA/父块不可拆合；未做浏览器视觉回归（环境限制，以 build + Vite 编译 + 代码走查代替）；跨 section 相邻块可合并（章节归属取左块）。


---

## 20. 开放 API 与 API Key（G-01，2026-12-17，对标 Dify/FastGPT/MaxKB 应用 Key）

### 20.1 密钥模型

`api_keys`：name / key_prefix（rk- 前 11 位）/ **key_hash（SHA-256，唯一）** / scopes / kb_ids / rate_limit（次/分）/ expires_at / enabled / last_used_at / use_count / created_by。
密钥格式 `rk-<32hex>`（secrets.token_hex(16)，128bit 熵）；**明文仅创建/轮换响应返回一次**，列表只给掩码 `rk-xxxx••••••••`；高熵密钥无需加盐，SHA-256 直查 O(1)。

### 20.2 业务端点（/api/v1，Bearer 鉴权）

| 端点 | scope | 说明 |
| --- | --- | --- |
| POST /retrieval | retrieval | 混合检索，跟随 KB 检索配置；返回 hits/三路分数/排名/kbConfig |
| POST /chat | chat | **同步**单轮问答（无会话记忆）：LLM 流式聚合为完整答案，失败回退本地抽取；机密证据自动本地回答；落 query_logs（user_id=apikey:{id}） |
| GET /kbs | 任意有效 Key | 该 Key 可访问的知识库 |
| GET /documents?kbId= | 任意有效 Key | 授权范围内 ready 文档元数据（含 tags） |

鉴权链：`auth.get_api_key`（Bearer/X-API-Key → 哈希查表 → enabled/expires 校验 → 使用计数）→ `require_api_scope` → `_key_scope`（请求 kbIds ⊆ 授权，否则 403；缺省=授权全集）→ `ratelimit.check(apikey:{id}, rate_limit, 60)`。
KB 授权语义：**kb_ids 空 = 全部 public 库；显式列表 = 精确范围（admin 可含 restricted）**。

### 20.3 管理端点（/api/admin/api-keys，会话 admin）

GET 列表 / POST 创建（返回 secret 一次）/ PATCH（name/scopes/kbIds/rateLimit/enabled/expiresDays）/ POST {id}/rotate（旧密钥立即失效）/ DELETE。校验：scopes ⊆ {retrieval,chat,read} 非空、kbIds 存在、rateLimit 1~600、expiresDays 1~3650。创建/更新/轮换/删除写 auth_audit（审计页可见）。

### 20.4 前端与文档

`/admin/api-keys`：Key 表格（掩码/scope/范围/限流/状态/最近使用/调用数）+ 创建编辑弹窗 + 一次性密钥弹窗（复制）+ curl 集成示例；OpenAPI 交互文档 `/docs`、导出 `/openapi.json`（FastAPI 原生，v1 端点带 open-api tag）。

### 20.5 验证与边界

- 新增 `tests/test_open_api.py` 7 用例；全量回归 **115 通过**；前端 13 通过、build 通过；线上 v1/管理路由、/docs、api_keys 迁移、Vite 编译冒烟通过。
- 边界：开放 chat 为同步单轮（无多轮会话/SSE 流式，后续可加 /chat/stream 与外部会话 key）；research 暂未开放；Key 无按日用量配额（仅每分钟限流）；调用方 IP 白名单未做。
- 运维备忘：Vite 在 stdin 结束时会自杀（`CI !== "true"` 时绑定 stdin end 监听），`npm run dev` 已对前端子进程固定 `CI=true`（R-88）；生产用 `npm run build` 静态部署不受影响。


---

## 21. UI / 交互走查与修复（2026-12-17）

### 21.1 方法

首次通过应用内浏览器（cua_repl + iab）**真实截图走查**：登录 → 总览看板 → 员工问答 → 文档管理 → Chunk 边界视图 → 召回测试 → 用量统计 → 开放 API。此前各轮受 ego-browser 不可用限制仅能做 build/编译级验证，本轮补齐了视觉级证据。

### 21.2 发现与修复

| # | 问题（截图证据） | 修复 |
| --- | --- | --- |
| 1 | **侧边栏导航截断**：13 个入口只显示 7 个，召回测试/日志/成员/模型配置/开放 API 全藏在 ~300px 滚动区，新功能不可发现 | R-89：brand 54→40 logo、nav item 50→34px、链路状态卡默认折叠（点击展开 chips）、sidebar gap 18→10；720p 核算 nav 可用 ~476px ≥ 需要 ~445px |
| 2 | 页头 h1 38px 过大，操作区被挤换行（召回测试页选择器与按钮分两行） | R-90：h1 27px、padding 20px，操作区一行容纳 |
| 3 | 文档表格 5 个文字按钮超宽，右侧「重命名/移动」「删除」被裁切 | R-91：保留「查看切分」文字按钮，其余改图标按钮+tooltip |
| 4 | 体检卡 CORS 白名单长 URL 溢出卡片 | R-91：detail/fix 加 overflow-wrap:anywhere |
| 5 | 用量统计按用户 tokens 恒为 0（开放 API 日志 message_id 为空，直连 messages 漏计） | R-92：改经 sessions 归属聚合 |
| 6 | 员工问答页首屏截图空白 | 排查为截图时机早于渲染（DOM 完整、二次截图正常），非 bug |

### 21.3 验证与限制

- 修复后：build 通过、前端 13 / 后端 115 测试通过、侧边栏尺寸核算通过。
- **限制**：修复后的截图复核被环境阻断——沙箱启动的 Vite 进程反复被环境回收（会话 SIGTERM / 进程树清理 / 审批超时），launchd 托管亦被回收。建议开发者在**自己的终端**运行 `npm run dev`（dev.mjs 已固化 CI=true 修复，不会再因 stdin 退出）；后端 8787 当前在线。
- 待后续浏览器可用时复核：侧边栏折叠态观感、图标按钮可发现性、移动端（≤768px）横向导航。


---

## 22. 运行方式（2026-12-17 更新）

### 22.1 单容器模式（推荐演示/交付，R-93）

```bash
npm run build          # 构建前端到 frontend/dist
npm run start:backend  # 或 dev:backend（热重载）
# 打开 http://localhost:8787 —— UI 与 API 同源同端口
```

- FastAPI 挂载 `/assets` 静态资源；非 `/api|/docs|/openapi.json|/metrics` 的 GET 404 由中间件兜底返回 `index.html`（SPA 客户端路由）。
- 前端 `VITE_API_BASE` 缺省为同源相对路径，无需 CORS/Cookie 跨域配置。
- 单容器部署时建议 `FRONTEND_URL=http://localhost:8787`（影响 OAuth 连接器回调与 Cookie Secure 判定）。
- 该模式只依赖一个后端进程，规避了开发环境 Vite 进程被回收的问题。

### 22.2 开发模式（热更新前端）

```bash
npm run dev            # dev.mjs 同时拉起 8787 后端 + 5173 Vite（前端子进程 CI=true 防 stdin 退出）
# 打开 http://localhost:5173（/api 经 Vite 代理到 8787）
```

- 若 5173 被环境回收，直接改用 8787 单容器模式（先 npm run build）。
- 管理员初始密码见后端启动日志或 `ADMIN_PASSWORD` 环境变量。


---

## 23. Quiet Indigo 设计系统（R-94，2026-12-18）

### 23.1 设计令牌（base.css :root）

| 令牌 | 值 | 用途 |
| --- | --- | --- |
| --blue / --blue-ink | #4f5ae8 / #3a43c7 | 冷静靛蓝主色（替代高饱和亮蓝） |
| --line / --line-2 | #e4e7ec / #eef0f3 | 发丝边框/分隔 |
| --shadow | 0 1px 2px + 0 1px 3px 微阴影 | 卡片默认（替代大扩散阴影） |
| --shadow-soft / --shadow-pop | 12px/24px 分层负扩散 | hover 抬升 / 弹层 |
| --radius / --radius-sm | 14px / 10px | 卡片/控件（替代 26px 泡泡圆角） |
| --ring | 0 0 0 4px rgba(79,90,232,.12) | 焦点环 |
| --ease | cubic-bezier(.22,.61,.36,1) | 统一缓动 |

背景：顶部靛蓝 5.5% 径向晕染 + 纵向浅灰渐变（fixed），克制不抢内容。

### 23.2 组件质感

- **徽章**：胶囊形（999px）、600 字重、Stripe 式柔和色对（green #ecfdf3/#067647 等）。
- **表格**：表头 10.5px uppercase + .6px 字距、行 hover #f8f9ff、tabular-nums、min-width 720（操作列图标化后不再裁切）。
- **按钮**：36px 高、9px 圆角；primary 靛蓝纵向渐变 + 内高光 + 双层投影；hover 抬升 1px、active scale .98；focus-visible 全局焦点环。
- **侧边栏**：active 项左侧 3px 指示条 + 靛蓝软底；图标默认浅灰、hover/active 着色；⌘K 触发器；链路状态默认折叠。
- **输入**：白底 9px 圆角 + 微阴影，hover 边框加深、focus 靛蓝环。
- **反馈图标**：👍👎 emoji 全部替换为线性 thumbs-up/down 图标（聊天/日志/详情）。

### 23.3 微交互

skeleton shimmer（800px 扫光）、页面 fade-rise .32s、卡片/统计卡 hover 抬升、source-card/followup-chip/rt-history hover、modal 背景 blur 6px、toast 弹入。

### 23.4 ⌘K 命令面板（CommandPalette.vue）

- 全局挂载（App.vue），`⌘K / Ctrl+K` 唤起、ESC 关闭、↑↓ 选择、↵ 打开；侧边栏「快速导航 ⌘K」按钮同步唤起（window 事件 `cmdk-open`）。
- 分组：页面导航（13 项，按角色过滤）+ 快捷操作（新建对话/上传/运行召回/用量）；中文标签 + 英文/拼音关键词模糊匹配；项带图标与路径提示。
- 窄屏（≤1120px 图标侧边栏）自动隐藏触发按钮避免换行。

### 23.5 验证

真实浏览器截图走查：宽屏看板/问答页/⌘K 面板、窄屏图标模式；build + 前端 13 + 后端 117 通过。设计变更纯 CSS/组件层，未触碰业务逻辑与 API。
