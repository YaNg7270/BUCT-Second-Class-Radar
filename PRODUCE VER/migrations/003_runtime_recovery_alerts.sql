-- 003_runtime_recovery_alerts.sql
-- Persistent collector health, cross-process refresh requests, parse recovery,
-- and auditable alert state.  Web and collector never share memory objects.

ALTER TABLE articles ADD COLUMN next_retry_at TEXT NOT NULL DEFAULT '';
ALTER TABLE articles ADD COLUMN max_parse_attempts INTEGER NOT NULL DEFAULT 3;

CREATE INDEX IF NOT EXISTS idx_articles_retry
ON articles(processing_state, next_retry_at);

CREATE TABLE IF NOT EXISTS collector_runtime (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    status TEXT NOT NULL DEFAULT 'starting',
    heartbeat_at TEXT NOT NULL DEFAULT '',
    last_cycle_started_at TEXT NOT NULL DEFAULT '',
    last_cycle_finished_at TEXT NOT NULL DEFAULT '',
    last_success_at TEXT NOT NULL DEFAULT '',
    feedwe_consecutive_failures INTEGER NOT NULL DEFAULT 0,
    last_error_class TEXT NOT NULL DEFAULT '',
    awaiting_parse INTEGER NOT NULL DEFAULT 0,
    parse_failed INTEGER NOT NULL DEFAULT 0,
    version TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL DEFAULT ''
);

INSERT OR IGNORE INTO collector_runtime(id) VALUES (1);

CREATE TABLE IF NOT EXISTS control_requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    request_type TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'PENDING',
    requested_at TEXT NOT NULL,
    started_at TEXT NOT NULL DEFAULT '',
    finished_at TEXT NOT NULL DEFAULT '',
    result_json TEXT NOT NULL DEFAULT '{}',
    error_class TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_control_requests_status
ON control_requests(status, requested_at);

CREATE TABLE IF NOT EXISTS alerts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    article_id INTEGER NOT NULL REFERENCES articles(id),
    event_type TEXT NOT NULL,
    channel TEXT NOT NULL,
    device_id INTEGER NOT NULL DEFAULT 0,
    priority TEXT NOT NULL DEFAULT 'normal',
    status TEXT NOT NULL DEFAULT 'QUEUED',
    payload_json TEXT NOT NULL DEFAULT '{}',
    attempts INTEGER NOT NULL DEFAULT 0,
    next_retry_at TEXT NOT NULL DEFAULT '',
    provider_message_id TEXT NOT NULL DEFAULT '',
    queued_at TEXT NOT NULL,
    provider_accepted_at TEXT NOT NULL DEFAULT '',
    device_received_at TEXT NOT NULL DEFAULT '',
    opened_at TEXT NOT NULL DEFAULT '',
    last_error TEXT NOT NULL DEFAULT '',
    UNIQUE(article_id, event_type, channel, device_id)
);

CREATE INDEX IF NOT EXISTS idx_alerts_dispatch
ON alerts(status, next_retry_at, queued_at);
