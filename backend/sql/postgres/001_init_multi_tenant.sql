-- =============================================================================
-- RAG SaaS 多租户 PostgreSQL 16 + RLS 初始化 DDL
-- =============================================================================
-- 说明：
-- 1. 业务表全部包含 tenant_id NOT NULL，并开启 ENABLE + FORCE ROW LEVEL SECURITY；
-- 2. 请求/任务事务内通过 `SELECT set_config('app.current_tenant_id', $1, true)` 绑定租户；
-- 3. 业务应用连接账号严禁授予 BYPASSRLS 权限；
-- 4. chunks.search_tsv 使用 jieba 空格分词 + PostgreSQL 内置 'simple' 字典 + GIN 索引，
--    无需安装 zhparser/pg_jieba 扩展即可在任意托管 RDS PostgreSQL 上运行中文全文检索。
-- =============================================================================

-- ---------- 平台全局表（不加 tenant_id） ----------

CREATE TABLE IF NOT EXISTS app_meta (
  key TEXT PRIMARY KEY,
  value TEXT
);

CREATE TABLE IF NOT EXISTS tenants (
  id TEXT PRIMARY KEY,
  slug TEXT NOT NULL UNIQUE,
  name TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'active',       -- active | suspended | trial
  plan TEXT NOT NULL DEFAULT 'enterprise',     -- free | pro | enterprise
  quotas JSONB NOT NULL DEFAULT '{}'::jsonb,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS tenant_domains (
  domain TEXT PRIMARY KEY,
  tenant_id TEXT NOT NULL DEFAULT NULLIF(current_setting('app.current_tenant_id', true), '') REFERENCES tenants(id) ON DELETE CASCADE,
  verified BOOLEAN NOT NULL DEFAULT FALSE,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS tenant_settings (
  tenant_id TEXT PRIMARY KEY REFERENCES tenants(id) ON DELETE CASCADE,
  branding JSONB NOT NULL DEFAULT '{}'::jsonb,
  model_config_enc TEXT NOT NULL DEFAULT '',
  embedding_signature TEXT NOT NULL DEFAULT '',
  security_policy JSONB NOT NULL DEFAULT '{}'::jsonb,
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 默认租户（供存量 SQLite 迁移回填使用）
INSERT INTO tenants (id, slug, name, status, plan)
VALUES ('tnt_default', 'default', '默认租户', 'active', 'enterprise')
ON CONFLICT (id) DO NOTHING;

-- ---------- 身份与权限 ----------

CREATE TABLE IF NOT EXISTS users (
  id TEXT PRIMARY KEY,
  tenant_id TEXT NOT NULL DEFAULT NULLIF(current_setting('app.current_tenant_id', true), '') REFERENCES tenants(id) ON DELETE CASCADE,
  username TEXT NOT NULL,
  display_name TEXT NOT NULL,
  password_hash TEXT NOT NULL,
  role TEXT NOT NULL DEFAULT 'member',
  department TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'active',
  token_version INTEGER NOT NULL DEFAULT 0,
  last_login_at TIMESTAMPTZ,
  created_at TIMESTAMPTZ NOT NULL,
  updated_at TIMESTAMPTZ NOT NULL,
  UNIQUE (tenant_id, username)
);
CREATE INDEX IF NOT EXISTS idx_users_tenant ON users(tenant_id);

CREATE TABLE IF NOT EXISTS knowledge_bases (
  id TEXT PRIMARY KEY,
  tenant_id TEXT NOT NULL DEFAULT NULLIF(current_setting('app.current_tenant_id', true), '') REFERENCES tenants(id) ON DELETE CASCADE,
  slug TEXT NOT NULL,
  name TEXT NOT NULL,
  description TEXT NOT NULL DEFAULT '',
  visibility TEXT NOT NULL DEFAULT 'public',
  classification TEXT NOT NULL DEFAULT 'L2',
  allow_external_llm INTEGER NOT NULL DEFAULT 1,
  default_strategy TEXT NOT NULL DEFAULT 'auto',
  sample_questions JSONB NOT NULL DEFAULT '[]'::jsonb,
  retrieval_config JSONB NOT NULL DEFAULT '{}'::jsonb,
  fallback_text TEXT NOT NULL DEFAULT '',
  created_at TIMESTAMPTZ NOT NULL,
  updated_at TIMESTAMPTZ NOT NULL,
  UNIQUE (tenant_id, slug)
);
CREATE INDEX IF NOT EXISTS idx_kbs_tenant ON knowledge_bases(tenant_id);

CREATE TABLE IF NOT EXISTS kb_permissions (
  tenant_id TEXT NOT NULL DEFAULT NULLIF(current_setting('app.current_tenant_id', true), '') REFERENCES tenants(id) ON DELETE CASCADE,
  kb_id TEXT NOT NULL REFERENCES knowledge_bases(id) ON DELETE CASCADE,
  user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  permission TEXT NOT NULL DEFAULT 'read',
  created_at TIMESTAMPTZ NOT NULL,
  PRIMARY KEY (kb_id, user_id)
);
CREATE INDEX IF NOT EXISTS idx_kb_perms_tenant ON kb_permissions(tenant_id);

CREATE TABLE IF NOT EXISTS auth_audit (
  id TEXT PRIMARY KEY,
  tenant_id TEXT NOT NULL DEFAULT NULLIF(current_setting('app.current_tenant_id', true), '') REFERENCES tenants(id) ON DELETE CASCADE,
  username TEXT NOT NULL DEFAULT '',
  user_id TEXT NOT NULL DEFAULT '',
  event TEXT NOT NULL,
  ip TEXT NOT NULL DEFAULT '',
  detail TEXT NOT NULL DEFAULT '',
  created_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_audit_tenant_created ON auth_audit(tenant_id, created_at DESC);

CREATE TABLE IF NOT EXISTS api_keys (
  id TEXT PRIMARY KEY,
  tenant_id TEXT NOT NULL DEFAULT NULLIF(current_setting('app.current_tenant_id', true), '') REFERENCES tenants(id) ON DELETE CASCADE,
  name TEXT NOT NULL,
  key_prefix TEXT NOT NULL,
  key_hash TEXT NOT NULL UNIQUE,
  scopes JSONB NOT NULL DEFAULT '[]'::jsonb,
  kb_ids JSONB NOT NULL DEFAULT '[]'::jsonb,
  rate_limit INTEGER NOT NULL DEFAULT 60,
  expires_at TIMESTAMPTZ,
  enabled INTEGER NOT NULL DEFAULT 1,
  last_used_at TIMESTAMPTZ,
  use_count INTEGER NOT NULL DEFAULT 0,
  created_by TEXT,
  created_at TIMESTAMPTZ NOT NULL,
  updated_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_api_keys_tenant ON api_keys(tenant_id);

-- ---------- 知识资产 ----------

CREATE TABLE IF NOT EXISTS data_sources (
  id TEXT PRIMARY KEY,
  tenant_id TEXT NOT NULL DEFAULT NULLIF(current_setting('app.current_tenant_id', true), '') REFERENCES tenants(id) ON DELETE CASCADE,
  kb_id TEXT NOT NULL REFERENCES knowledge_bases(id) ON DELETE CASCADE,
  provider TEXT NOT NULL,
  name TEXT NOT NULL,
  credentials_enc TEXT NOT NULL,
  config_json JSONB NOT NULL DEFAULT '{}'::jsonb,
  sync_cron TEXT NOT NULL DEFAULT '',
  enabled INTEGER NOT NULL DEFAULT 1,
  last_sync_at TIMESTAMPTZ,
  last_sync_status TEXT,
  last_sync_error TEXT,
  next_sync_at TIMESTAMPTZ,
  created_at TIMESTAMPTZ NOT NULL,
  updated_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sources_tenant ON data_sources(tenant_id);

CREATE TABLE IF NOT EXISTS documents (
  id TEXT PRIMARY KEY,
  tenant_id TEXT NOT NULL DEFAULT NULLIF(current_setting('app.current_tenant_id', true), '') REFERENCES tenants(id) ON DELETE CASCADE,
  kb_id TEXT REFERENCES knowledge_bases(id) ON DELETE SET NULL,
  kb TEXT NOT NULL DEFAULT 'default',
  source_id TEXT,
  source_type TEXT NOT NULL DEFAULT 'upload',
  external_id TEXT NOT NULL DEFAULT '',
  source_url TEXT NOT NULL DEFAULT '',
  external_version TEXT NOT NULL DEFAULT '',
  content_hash TEXT NOT NULL DEFAULT '',
  last_synced_at TIMESTAMPTZ,
  name TEXT NOT NULL,
  ext TEXT NOT NULL,
  size BIGINT NOT NULL DEFAULT 0,
  path TEXT,
  status TEXT NOT NULL DEFAULT 'ready',
  stale INTEGER NOT NULL DEFAULT 0,
  parse_mode TEXT NOT NULL DEFAULT 'native',
  strategy TEXT NOT NULL DEFAULT 'auto',
  page_count INTEGER NOT NULL DEFAULT 0,
  char_count INTEGER NOT NULL DEFAULT 0,
  table_count INTEGER NOT NULL DEFAULT 0,
  image_count INTEGER NOT NULL DEFAULT 0,
  chunk_count INTEGER NOT NULL DEFAULT 0,
  token_count INTEGER NOT NULL DEFAULT 0,
  tags JSONB NOT NULL DEFAULT '[]'::jsonb,
  metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
  error TEXT,
  meta JSONB NOT NULL DEFAULT '{}'::jsonb,
  created_at TIMESTAMPTZ NOT NULL,
  updated_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_docs_tenant_kb ON documents(tenant_id, kb_id);
CREATE INDEX IF NOT EXISTS idx_docs_tenant_status ON documents(tenant_id, status);
CREATE INDEX IF NOT EXISTS idx_docs_tags_gin ON documents USING GIN (tags);

CREATE TABLE IF NOT EXISTS sections (
  id TEXT PRIMARY KEY,
  tenant_id TEXT NOT NULL DEFAULT NULLIF(current_setting('app.current_tenant_id', true), '') REFERENCES tenants(id) ON DELETE CASCADE,
  doc_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
  idx INTEGER NOT NULL,
  title TEXT NOT NULL,
  level INTEGER NOT NULL DEFAULT 1,
  path TEXT,
  page INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_sections_doc ON sections(doc_id);

CREATE TABLE IF NOT EXISTS chunks (
  id TEXT PRIMARY KEY,
  tenant_id TEXT NOT NULL DEFAULT NULLIF(current_setting('app.current_tenant_id', true), '') REFERENCES tenants(id) ON DELETE CASCADE,
  doc_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
  section_id TEXT,
  parent_id TEXT,
  idx INTEGER NOT NULL,
  content TEXT NOT NULL,
  chunk_type TEXT NOT NULL DEFAULT 'text',
  qa_question TEXT,
  protected INTEGER NOT NULL DEFAULT 0,
  tokens INTEGER NOT NULL DEFAULT 0,
  start_offset INTEGER NOT NULL DEFAULT 0,
  end_offset INTEGER NOT NULL DEFAULT 0,
  page INTEGER NOT NULL DEFAULT 1,
  enabled INTEGER NOT NULL DEFAULT 1,
  vector_id TEXT,
  vector BYTEA,
  keywords JSONB NOT NULL DEFAULT '[]'::jsonb,
  tokens_text TEXT NOT NULL DEFAULT '',
  search_tsv TSVECTOR GENERATED ALWAYS AS (to_tsvector('simple', coalesce(tokens_text, ''))) STORED,
  created_at TIMESTAMPTZ NOT NULL,
  updated_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_chunks_tenant_doc ON chunks(tenant_id, doc_id);
CREATE INDEX IF NOT EXISTS idx_chunks_enabled ON chunks(enabled);
CREATE INDEX IF NOT EXISTS idx_chunks_search_tsv ON chunks USING GIN (search_tsv);

CREATE TABLE IF NOT EXISTS ingest_jobs (
  id TEXT PRIMARY KEY,
  tenant_id TEXT NOT NULL DEFAULT NULLIF(current_setting('app.current_tenant_id', true), '') REFERENCES tenants(id) ON DELETE CASCADE,
  job_type TEXT NOT NULL,
  kb_id TEXT,
  source_id TEXT,
  doc_id TEXT,
  created_by TEXT,
  status TEXT NOT NULL DEFAULT 'queued',
  progress INTEGER NOT NULL DEFAULT 0,
  stage TEXT NOT NULL DEFAULT 'queued',
  total_items INTEGER NOT NULL DEFAULT 1,
  done_items INTEGER NOT NULL DEFAULT 0,
  detail TEXT NOT NULL DEFAULT '',
  error TEXT,
  created_at TIMESTAMPTZ NOT NULL,
  started_at TIMESTAMPTZ,
  finished_at TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS idx_jobs_tenant_status ON ingest_jobs(tenant_id, status);

CREATE TABLE IF NOT EXISTS ingest_events (
  id TEXT PRIMARY KEY,
  tenant_id TEXT NOT NULL DEFAULT NULLIF(current_setting('app.current_tenant_id', true), '') REFERENCES tenants(id) ON DELETE CASCADE,
  doc_id TEXT,
  stage TEXT,
  status TEXT,
  detail TEXT,
  ms INTEGER NOT NULL DEFAULT 0,
  created_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_events_tenant_doc ON ingest_events(tenant_id, doc_id);

-- ---------- 问答、反馈与调优 ----------

CREATE TABLE IF NOT EXISTS sessions (
  id TEXT PRIMARY KEY,
  tenant_id TEXT NOT NULL DEFAULT NULLIF(current_setting('app.current_tenant_id', true), '') REFERENCES tenants(id) ON DELETE CASCADE,
  user_id TEXT,
  kb_ids JSONB NOT NULL DEFAULT '[]'::jsonb,
  title TEXT NOT NULL,
  summary TEXT,
  message_count INTEGER NOT NULL DEFAULT 0,
  created_at TIMESTAMPTZ NOT NULL,
  updated_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sessions_tenant_user ON sessions(tenant_id, user_id, updated_at DESC);

CREATE TABLE IF NOT EXISTS messages (
  id TEXT PRIMARY KEY,
  tenant_id TEXT NOT NULL DEFAULT NULLIF(current_setting('app.current_tenant_id', true), '') REFERENCES tenants(id) ON DELETE CASCADE,
  session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
  role TEXT NOT NULL,
  content TEXT NOT NULL,
  meta JSONB NOT NULL DEFAULT '{}'::jsonb,
  created_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_messages_session ON messages(session_id, created_at);

CREATE TABLE IF NOT EXISTS message_feedback (
  id TEXT PRIMARY KEY,
  tenant_id TEXT NOT NULL DEFAULT NULLIF(current_setting('app.current_tenant_id', true), '') REFERENCES tenants(id) ON DELETE CASCADE,
  message_id TEXT NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
  session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
  user_id TEXT NOT NULL,
  rating INTEGER NOT NULL,
  reason TEXT NOT NULL DEFAULT '',
  created_at TIMESTAMPTZ NOT NULL,
  UNIQUE (message_id, user_id)
);
CREATE INDEX IF NOT EXISTS idx_feedback_tenant ON message_feedback(tenant_id);

CREATE TABLE IF NOT EXISTS query_logs (
  id TEXT PRIMARY KEY,
  tenant_id TEXT NOT NULL DEFAULT NULLIF(current_setting('app.current_tenant_id', true), '') REFERENCES tenants(id) ON DELETE CASCADE,
  session_id TEXT,
  user_id TEXT,
  kb_ids JSONB NOT NULL DEFAULT '[]'::jsonb,
  message_id TEXT NOT NULL DEFAULT '',
  question TEXT NOT NULL,
  answer TEXT,
  mode TEXT,
  latency_ms INTEGER NOT NULL DEFAULT 0,
  top_score DOUBLE PRECISION NOT NULL DEFAULT 0,
  source_count INTEGER NOT NULL DEFAULT 0,
  insufficient INTEGER NOT NULL DEFAULT 0,
  feedback INTEGER NOT NULL DEFAULT 0,
  research INTEGER NOT NULL DEFAULT 0,
  created_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_logs_tenant_created ON query_logs(tenant_id, created_at DESC);

CREATE TABLE IF NOT EXISTS recall_tests (
  id TEXT PRIMARY KEY,
  tenant_id TEXT NOT NULL DEFAULT NULLIF(current_setting('app.current_tenant_id', true), '') REFERENCES tenants(id) ON DELETE CASCADE,
  kb_id TEXT NOT NULL REFERENCES knowledge_bases(id) ON DELETE CASCADE,
  query TEXT NOT NULL,
  expected_doc_id TEXT,
  expected_chunk_id TEXT,
  expected_terms JSONB NOT NULL DEFAULT '[]'::jsonb,
  note TEXT NOT NULL DEFAULT '',
  created_at TIMESTAMPTZ NOT NULL,
  updated_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_recall_tests_kb ON recall_tests(tenant_id, kb_id);

CREATE TABLE IF NOT EXISTS recall_runs (
  id TEXT PRIMARY KEY,
  tenant_id TEXT NOT NULL DEFAULT NULLIF(current_setting('app.current_tenant_id', true), '') REFERENCES tenants(id) ON DELETE CASCADE,
  kb_id TEXT NOT NULL,
  total INTEGER NOT NULL DEFAULT 0,
  hit_count INTEGER NOT NULL DEFAULT 0,
  hit_rate DOUBLE PRECISION NOT NULL DEFAULT 0,
  results JSONB NOT NULL DEFAULT '[]'::jsonb,
  created_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_recall_runs_kb ON recall_runs(tenant_id, kb_id);

CREATE TABLE IF NOT EXISTS answer_corrections (
  id TEXT PRIMARY KEY,
  tenant_id TEXT NOT NULL DEFAULT NULLIF(current_setting('app.current_tenant_id', true), '') REFERENCES tenants(id) ON DELETE CASCADE,
  message_id TEXT NOT NULL,
  session_id TEXT,
  kb_id TEXT,
  question TEXT,
  corrected_answer TEXT NOT NULL,
  add_to_kb INTEGER NOT NULL DEFAULT 0,
  chunk_id TEXT,
  created_by TEXT,
  created_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_corrections_msg ON answer_corrections(tenant_id, message_id);

-- ---------- IM 渠道 ----------

CREATE TABLE IF NOT EXISTS im_bots (
  id TEXT PRIMARY KEY,
  tenant_id TEXT NOT NULL DEFAULT NULLIF(current_setting('app.current_tenant_id', true), '') REFERENCES tenants(id) ON DELETE CASCADE,
  name TEXT NOT NULL,
  provider TEXT NOT NULL,
  kb_ids JSONB NOT NULL DEFAULT '[]'::jsonb,
  credentials_enc TEXT NOT NULL DEFAULT '',
  enabled INTEGER NOT NULL DEFAULT 1,
  rate_limit INTEGER NOT NULL DEFAULT 60,
  greeting TEXT NOT NULL DEFAULT '',
  show_sources INTEGER NOT NULL DEFAULT 1,
  last_event_at TIMESTAMPTZ,
  use_count INTEGER NOT NULL DEFAULT 0,
  created_by TEXT,
  created_at TIMESTAMPTZ NOT NULL,
  updated_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_im_bots_tenant ON im_bots(tenant_id);

CREATE TABLE IF NOT EXISTS im_event_dedup (
  event_id TEXT PRIMARY KEY,
  tenant_id TEXT NOT NULL DEFAULT NULLIF(current_setting('app.current_tenant_id', true), '') REFERENCES tenants(id) ON DELETE CASCADE,
  provider TEXT NOT NULL,
  created_at TIMESTAMPTZ NOT NULL
);

-- ---------- Row-Level Security (RLS) 纵深隔离 ----------

DO $$
DECLARE
  tbl TEXT;
BEGIN
  FOREACH tbl IN ARRAY ARRAY[
    'users', 'knowledge_bases', 'kb_permissions', 'auth_audit', 'api_keys',
    'data_sources', 'documents', 'sections', 'chunks', 'ingest_jobs', 'ingest_events',
    'sessions', 'messages', 'message_feedback', 'query_logs',
    'recall_tests', 'recall_runs', 'answer_corrections',
    'im_bots', 'im_event_dedup'
  ]
  LOOP
    EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', tbl);
    EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', tbl);
    EXECUTE format('DROP POLICY IF EXISTS tenant_isolation ON %I', tbl);
    EXECUTE format(
      'CREATE POLICY tenant_isolation ON %I '
      'USING (tenant_id = current_setting(''app.current_tenant_id'', true)) '
      'WITH CHECK (tenant_id = current_setting(''app.current_tenant_id'', true))',
      tbl
    );
  END LOOP;
END $$;
