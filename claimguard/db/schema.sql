-- ClaimGuard 資料庫結構（PostgreSQL + pgvector）
-- 由 scripts/build_index.py 建立；{dim} 會被替換成 EMBEDDING_DIM

CREATE EXTENSION IF NOT EXISTS vector;

-- 裁罰案例庫
CREATE TABLE IF NOT EXISTS cases (
    case_id         TEXT PRIMARY KEY,
    industry        TEXT NOT NULL,
    product_name    TEXT NOT NULL,
    channel         TEXT,
    decision_date   DATE,
    ad_claims       TEXT NOT NULL,          -- 送去 embedding 的原文
    violation_text  TEXT,
    law             TEXT,
    fine            INTEGER,
    tags            TEXT[] NOT NULL DEFAULT '{}',
    trigger_words   JSONB NOT NULL DEFAULT '{}',
    source_url      TEXT,
    embedding       vector({dim}) NOT NULL
);
CREATE INDEX IF NOT EXISTS cases_tags_idx ON cases USING GIN (tags);
CREATE INDEX IF NOT EXISTS cases_industry_idx ON cases (industry);
CREATE INDEX IF NOT EXISTS cases_embedding_idx ON cases USING hnsw (embedding vector_cosine_ops);

-- 法條庫（依條切塊；認定準則附件依頁切塊）
CREATE TABLE IF NOT EXISTS laws (
    chunk_id        TEXT PRIMARY KEY,
    law_name        TEXT NOT NULL,
    article         TEXT NOT NULL,
    chunk_type      TEXT NOT NULL,          -- article / attachment
    chapter         TEXT,
    text            TEXT NOT NULL,
    industries      TEXT[] NOT NULL,
    law_level       TEXT,
    version_date    DATE,
    url             TEXT,
    embedding       vector({dim}) NOT NULL
);
CREATE INDEX IF NOT EXISTS laws_industries_idx ON laws USING GIN (industries);
CREATE INDEX IF NOT EXISTS laws_embedding_idx ON laws USING hnsw (embedding vector_cosine_ops);

-- 各標籤在案例中的比例（風險分數用），由 cases 表即時統計
CREATE OR REPLACE VIEW tag_prevalence AS
SELECT t.tag,
       COUNT(*)::float / (SELECT COUNT(*) FROM cases) AS p,
       COUNT(*) AS n
FROM cases, UNNEST(tags) AS t(tag)
GROUP BY t.tag;
