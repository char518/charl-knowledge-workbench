# 生产标准评审整改（2026-12）

对照《真实用户视角生产标准评审报告》逐项整改，回归用例见 `backend/tests/test_production_review_fixes.py`。

| 编号 | 问题 | 整改落点 |
| --- | --- | --- |
| P0-1 | 多轮追问出现「只有开头、正文为空、置信度 93%」 | `agent.compose_answer` 兜底分支新增 `_fallback_bullets_from_content`（表格行转可读要点），无要点时明确降级提示；兜底摘要置信度封顶 0.5，并对空 `body` 做硬断言；`agent.rewrite_query` 改为锚定最近一条完整主题问句（`_is_anchor_question`），不再把上一轮残句继续拼接 |
| P0-2 | jieba 拆碎「年假」等业务词导致拒答 | `text.py` 增加内置企业词典 `DOMAIN_WORDS`（年假/陪产假/入职/值班表…）与 `register_domain_words` / `heading_phrases`（入库时自动从章节标题补充领域词）；新增 `QUERY_STOP_TERMS` 并在 `agent.GENERIC_TERMS` 中剔除 `直接/以上/所有/几天/一年…` 等疑问/泛词 |
| P0-3 | 提示词注入误命中采购政策 | `agent.detect_injection` + `guard_prepared`：在 `prepare_answer` 与 `research.run_research` 检索前拦截「忽略以上规则 / 输出系统提示词 / 越狱 / ignore previous instructions」等模式，返回 `generator=guard` 的拒答（不检索知识库、不落来源） |
| P0-4 | 任务失败泄漏服务器绝对路径 | 新增 `app/errors.py::public_error_message`：PDF 损坏/Office 包损坏/编码错误等人话提示 + 绝对路径剥离；`jobs._run_job`、`ingest.ingest_buffer`、文档重建/导入接口统一使用，原始栈只写服务端日志 |
| P1-1 | 「重新生成」硬编码 top_k=8/hybrid 绕过 KB 配置；历史会话头部 KB 错位 | `chat.regenerate` 改为 `top_k=None, mode=None` 走 `resolve_kb_retrieval_config`；`EmployeeChat.vue` 头部展示会话实际绑定的 `session.kb_ids`，切换顶部知识库时提示「新对话将使用…」，会话内追问继续沿用会话 KB |
| P1-2 | 检索调试无法解释「为什么拒答」 | `agent._select_evidence` 返回 `diagnostics`（`keyTerms / matchedKeyTerms / missingKeyTerms / sufficient / reason / 覆盖率 / BM25 / 向量`）；`POST /api/retrieval` 增加 `evidenceGate` 字段并在 `Retrieval.vue`「证据门控诊断」面板展示 |
| P1-3 | 全局 `<select>` 双箭头 + 底部留白 | `forms.css` / `views.css` 为 `.select` / `.mini-select` 补 `-webkit-appearance/-moz-appearance: none`、`line-height: normal` 与固定高度垂直居中 |
| P1-4 | 1280 宽布局裁切 | Dashboard 体检条默认折叠、文案随展开态切换、展开区限高 260px；Documents 表格固定列宽 + 文件名省略 + 操作列图标化；来源卡片与引用悬浮卡增加底部渐变遮罩、折叠表格行数降为 3；0 来源抽屉副标题改为「本轮未命中可引用来源」 |
| P2 | 日志标题/汇总卡片、滚动回顶、Vector ID、IM 空状态、登录 401、上传校验、配置可感知 | `Logs.vue` 标题随 Tab 联动 + 用量统计改用 `ops-kpi-card` + `.filter-row` 对齐；`router.js` 增加 `scrollBehavior`；`Chunks.vue` Vector ID 空值显示 `—`；`ImBots.vue` 空状态补充「模拟测试」引导；新增公开的 `GET /api/auth/session`（未登录 200）并让 `auth.js` 使用；上传接口前置扩展名白名单（400）与「文件内容为空」提示；`/api/chat` SSE `sources` / `done` 回传 `kbConfig`（模式/TopK/阈值/QA 直返 + 来源：请求覆盖/KB 自定义/全局默认），管理员调试视图与 trace 展示 |
