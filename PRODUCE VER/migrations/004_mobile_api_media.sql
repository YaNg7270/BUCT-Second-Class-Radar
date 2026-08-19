-- 004_mobile_api_media.sql
-- mobile-api-v1 fields, one-time pairing, device credentials, cached media,
-- deterministic QR results, and AI placeholders. Plaintext secrets are never stored.

ALTER TABLE articles ADD COLUMN screening_layer TEXT NOT NULL DEFAULT 'D';
ALTER TABLE articles ADD COLUMN revision INTEGER NOT NULL DEFAULT 1;
ALTER TABLE articles ADD COLUMN summary_origin TEXT NOT NULL DEFAULT 'deterministic';
ALTER TABLE articles ADD COLUMN registration_start_raw TEXT NOT NULL DEFAULT '';
ALTER TABLE articles ADD COLUMN registration_start_at TEXT NOT NULL DEFAULT '';
ALTER TABLE articles ADD COLUMN registration_start_resolution TEXT NOT NULL DEFAULT 'unknown';
ALTER TABLE articles ADD COLUMN activity_time_at TEXT NOT NULL DEFAULT '';
ALTER TABLE articles ADD COLUMN activity_time_resolution TEXT NOT NULL DEFAULT 'unknown';
ALTER TABLE articles ADD COLUMN deadline_at TEXT NOT NULL DEFAULT '';
ALTER TABLE articles ADD COLUMN deadline_resolution TEXT NOT NULL DEFAULT 'unknown';
ALTER TABLE articles ADD COLUMN field_evidence TEXT NOT NULL DEFAULT '{}';
ALTER TABLE articles ADD COLUMN parse_error_category TEXT NOT NULL DEFAULT '';
ALTER TABLE articles ADD COLUMN qr_status TEXT NOT NULL DEFAULT 'missing';
ALTER TABLE articles ADD COLUMN ai_state TEXT NOT NULL DEFAULT 'disabled';
ALTER TABLE articles ADD COLUMN ai_summary TEXT NOT NULL DEFAULT '';
ALTER TABLE articles ADD COLUMN ai_fields TEXT NOT NULL DEFAULT '{}';
ALTER TABLE articles ADD COLUMN ai_evidence TEXT NOT NULL DEFAULT '{}';
ALTER TABLE articles ADD COLUMN ai_model_version TEXT NOT NULL DEFAULT '';

CREATE INDEX IF NOT EXISTS idx_articles_mobile_sync
ON articles(updated_at, id);
CREATE INDEX IF NOT EXISTS idx_articles_screening
ON articles(screening_layer, updated_at);

CREATE TABLE IF NOT EXISTS pairing_codes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code_salt TEXT NOT NULL,
    code_hash TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    used_at TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_pairing_codes_expiry
ON pairing_codes(expires_at, used_at);

CREATE TABLE IF NOT EXISTS devices (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    public_id TEXT NOT NULL UNIQUE,
    token_hash TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL DEFAULT '',
    platform TEXT NOT NULL DEFAULT 'android',
    push_provider TEXT NOT NULL DEFAULT 'mipush',
    reg_id TEXT NOT NULL DEFAULT '',
    app_version TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    last_registered_at TEXT NOT NULL DEFAULT '',
    revoked_at TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_devices_active
ON devices(revoked_at, push_provider);

CREATE TABLE IF NOT EXISTS media (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    article_id INTEGER NOT NULL REFERENCES articles(id),
    purpose TEXT NOT NULL,
    storage_path TEXT NOT NULL,
    mime_type TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    width INTEGER NOT NULL DEFAULT 0,
    height INTEGER NOT NULL DEFAULT 0,
    sha256 TEXT NOT NULL,
    qr_status TEXT NOT NULL DEFAULT 'poster_fallback',
    decoded_url TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    UNIQUE(article_id, purpose, sha256)
);

CREATE INDEX IF NOT EXISTS idx_media_article
ON media(article_id, purpose, id);
