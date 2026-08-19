-- 007_ai_review_recall.sql
-- Visible manual-review state for full-source AI review and rule/AI arbitration.

ALTER TABLE articles ADD COLUMN review_required INTEGER NOT NULL DEFAULT 0;
ALTER TABLE articles ADD COLUMN review_reason TEXT NOT NULL DEFAULT '';

CREATE INDEX IF NOT EXISTS idx_articles_review_required
ON articles(review_required, updated_at);
