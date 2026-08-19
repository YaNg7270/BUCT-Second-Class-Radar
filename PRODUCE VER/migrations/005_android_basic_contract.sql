-- 005_android_basic_contract.sql
-- Frozen Android basic-client pairing metadata for mobile-api-v1.

ALTER TABLE devices ADD COLUMN client_device_id TEXT NOT NULL DEFAULT '';
CREATE INDEX IF NOT EXISTS idx_devices_client_device_id
ON devices(client_device_id, revoked_at);

