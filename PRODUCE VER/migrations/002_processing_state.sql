-- 002_processing_state.sql —— 处理状态字段（§5.1 状态机、§7.2）
-- DISCOVERED → FETCHING → CLASSIFIED / PARSE_FAILED；
-- 先发现后完善：正文失败保留发现记录，不撤回、不重复告警。

ALTER TABLE articles ADD COLUMN processing_state TEXT NOT NULL DEFAULT 'DISCOVERED';
ALTER TABLE articles ADD COLUMN parse_attempts INTEGER NOT NULL DEFAULT 0;
ALTER TABLE articles ADD COLUMN parse_error TEXT NOT NULL DEFAULT '';
ALTER TABLE articles ADD COLUMN alert_sent_at TEXT NOT NULL DEFAULT '';
ALTER TABLE articles ADD COLUMN classified_at TEXT NOT NULL DEFAULT '';

CREATE INDEX IF NOT EXISTS idx_articles_state ON articles(processing_state);
