-- 001_initial.sql —— 正式版初始表结构（§7.2）
-- 迁移由 db.py 按文件名顺序执行；每次迁移前自动在线备份。

CREATE TABLE IF NOT EXISTS sources (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    enabled INTEGER NOT NULL DEFAULT 1,
    provider TEXT NOT NULL DEFAULT 'feedwe',
    last_success_at TEXT NOT NULL DEFAULT '',
    last_check_at TEXT NOT NULL DEFAULT '',
    consecutive_failures INTEGER NOT NULL DEFAULT 0,
    last_error TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS articles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_id INTEGER NOT NULL REFERENCES sources(id),
    provider TEXT NOT NULL,
    external_id TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL,
    url TEXT NOT NULL,
    normalized_url TEXT NOT NULL UNIQUE,
    published_at TEXT NOT NULL DEFAULT '',
    discovered_at TEXT NOT NULL,
    first_seen_at TEXT NOT NULL,
    summary TEXT NOT NULL DEFAULT '',
    content_text TEXT NOT NULL DEFAULT '',
    content_hash TEXT NOT NULL DEFAULT '',
    account_name TEXT NOT NULL DEFAULT '',
    source_verification TEXT NOT NULL,
    article_kind TEXT NOT NULL DEFAULT '',
    second_class_relevance TEXT NOT NULL DEFAULT '',
    urgency TEXT NOT NULL DEFAULT '',
    dimensions TEXT NOT NULL DEFAULT '[]',
    activity_time TEXT NOT NULL DEFAULT '',
    deadline TEXT NOT NULL DEFAULT '',
    location TEXT NOT NULL DEFAULT '',
    signup_url TEXT NOT NULL DEFAULT '',
    matched_rules TEXT NOT NULL DEFAULT '[]',
    matched_terms TEXT NOT NULL DEFAULT '[]',
    classification_reason TEXT NOT NULL DEFAULT '',
    classification_confidence TEXT NOT NULL DEFAULT '',
    rule_version TEXT NOT NULL DEFAULT '',
    event_fingerprint TEXT NOT NULL DEFAULT '',
    duplicate_reason TEXT NOT NULL DEFAULT '',
    publish_to_discovery_seconds INTEGER,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (provider, external_id)
);

CREATE INDEX IF NOT EXISTS idx_articles_source ON articles(source_id);
CREATE INDEX IF NOT EXISTS idx_articles_discovered ON articles(discovered_at DESC);
CREATE INDEX IF NOT EXISTS idx_articles_kind ON articles(article_kind);
CREATE INDEX IF NOT EXISTS idx_articles_hash ON articles(source_id, content_hash);
CREATE INDEX IF NOT EXISTS idx_articles_event ON articles(event_fingerprint);

-- 事件级聚合（§6.4 两层去重第二层）：只影响展示，从不删除文章
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fingerprint TEXT NOT NULL UNIQUE,
    canonical_title TEXT NOT NULL DEFAULT '',
    first_article_id INTEGER NOT NULL REFERENCES articles(id),
    status TEXT NOT NULL DEFAULT 'suspected',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS article_events (
    article_id INTEGER NOT NULL REFERENCES articles(id),
    event_id INTEGER NOT NULL REFERENCES events(id),
    duplicate_reason TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (article_id, event_id)
);
