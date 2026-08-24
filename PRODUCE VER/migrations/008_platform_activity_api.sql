-- 008_platform_activity_api.sql
-- Persistent change sequence for the public platform A-layer snapshot/delta API.

CREATE TABLE IF NOT EXISTS platform_activity_changes (
    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
    article_id INTEGER NOT NULL,
    revision INTEGER NOT NULL,
    changed_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_platform_activity_changes_article
ON platform_activity_changes(article_id, sequence);

-- Existing A-layer activities form the initial change history.
INSERT INTO platform_activity_changes(article_id, revision, changed_at)
SELECT id, revision, COALESCE(NULLIF(updated_at, ''), created_at)
FROM articles
WHERE screening_layer = 'A'
ORDER BY updated_at ASC, id ASC;

CREATE TRIGGER IF NOT EXISTS trg_platform_activity_insert
AFTER INSERT ON articles
WHEN NEW.screening_layer = 'A'
BEGIN
    INSERT INTO platform_activity_changes(article_id, revision, changed_at)
    VALUES (
        NEW.id,
        NEW.revision,
        COALESCE(NULLIF(NEW.updated_at, ''), CURRENT_TIMESTAMP)
    );
END;

CREATE TRIGGER IF NOT EXISTS trg_platform_activity_update
AFTER UPDATE OF revision, screening_layer ON articles
WHEN OLD.screening_layer = 'A' OR NEW.screening_layer = 'A'
BEGIN
    INSERT INTO platform_activity_changes(article_id, revision, changed_at)
    VALUES (
        NEW.id,
        NEW.revision,
        COALESCE(NULLIF(NEW.updated_at, ''), CURRENT_TIMESTAMP)
    );
END;

CREATE TRIGGER IF NOT EXISTS trg_platform_activity_delete
AFTER DELETE ON articles
WHEN OLD.screening_layer = 'A'
BEGIN
    INSERT INTO platform_activity_changes(article_id, revision, changed_at)
    VALUES (
        OLD.id,
        OLD.revision,
        COALESCE(NULLIF(OLD.updated_at, ''), CURRENT_TIMESTAMP)
    );
END;
