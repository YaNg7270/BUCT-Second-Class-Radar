-- 006_ai_review.sql
-- Persistent DeepSeek review queue and backward-compatible mobile status fields.

ALTER TABLE articles ADD COLUMN classification_origin TEXT NOT NULL DEFAULT 'rule';
ALTER TABLE articles ADD COLUMN ai_confidence TEXT NOT NULL DEFAULT '';
ALTER TABLE articles ADD COLUMN rule_snapshot TEXT NOT NULL DEFAULT '{}';

CREATE TABLE IF NOT EXISTS ai_reviews (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    article_id INTEGER NOT NULL REFERENCES articles(id),
    prompt_version TEXT NOT NULL,
    model TEXT NOT NULL,
    mode TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'pending',
    attempts INTEGER NOT NULL DEFAULT 0,
    next_retry_at TEXT NOT NULL DEFAULT '',
    input_hash TEXT NOT NULL DEFAULT '',
    rule_snapshot TEXT NOT NULL DEFAULT '{}',
    result_json TEXT NOT NULL DEFAULT '{}',
    evidence_json TEXT NOT NULL DEFAULT '[]',
    prompt_tokens INTEGER NOT NULL DEFAULT 0,
    completion_tokens INTEGER NOT NULL DEFAULT 0,
    last_error_code TEXT NOT NULL DEFAULT '',
    requested_at TEXT NOT NULL,
    started_at TEXT NOT NULL DEFAULT '',
    completed_at TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL,
    UNIQUE(article_id, prompt_version)
);

CREATE INDEX IF NOT EXISTS idx_ai_reviews_queue
ON ai_reviews(state, next_retry_at, requested_at);

CREATE TABLE IF NOT EXISTS ai_runtime (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    status TEXT NOT NULL DEFAULT 'disabled',
    mode TEXT NOT NULL DEFAULT 'off',
    model TEXT NOT NULL DEFAULT '',
    heartbeat_at TEXT NOT NULL DEFAULT '',
    last_success_at TEXT NOT NULL DEFAULT '',
    last_error_code TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL DEFAULT ''
);

INSERT OR IGNORE INTO ai_runtime(id) VALUES (1);
