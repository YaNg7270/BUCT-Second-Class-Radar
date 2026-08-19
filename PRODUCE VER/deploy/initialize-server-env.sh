#!/bin/sh
set -eu

# 首次部署用：在服务器本地生成管理令牌，密钥不会经过开发机或终端输出。
# 重复执行会轮换管理令牌；FeedWe 与 MiPush 凭据仍需管理员单独填写。
umask 077
install -d -o root -g root -m 0750 /etc/buct-radar

admin_token="$(openssl rand -hex 32)"
cursor_secret="$(openssl rand -hex 32)"
temporary_file="$(mktemp /etc/buct-radar/radar.env.XXXXXX)"
trap 'rm -f "$temporary_file"' EXIT

{
    printf '%s\n' 'FEEDWE_API_KEY='
    printf '%s\n' 'DEEPSEEK_API_KEY='
    printf '%s\n' 'RADAR_AI_MODE=off'
    printf '%s\n' 'RADAR_AI_MODEL=deepseek-v4-flash'
    printf '%s\n' 'RADAR_AI_TIMEOUT_SECONDS=20'
    printf '%s\n' 'RADAR_AI_MAX_INPUT_CHARS=24000'
    printf '%s\n' 'RADAR_AI_MAX_ATTEMPTS=3'
    printf 'RADAR_ADMIN_TOKEN=%s\n' "$admin_token"
    printf 'RADAR_CURSOR_SECRET=%s\n' "$cursor_secret"
    printf '%s\n' 'RADAR_DATA_DIR=/var/lib/buct-radar'
    printf '%s\n' 'RADAR_LOG_DIR=/var/log/buct-radar'
    printf '%s\n' 'RADAR_BACKUP_DIR=/var/backups/buct-radar'
    printf '%s\n' 'RADAR_MEDIA_DIR=/var/lib/buct-radar/media'
    printf '%s\n' 'MIPUSH_APP_SECRET='
    printf '%s\n' 'MIPUSH_PACKAGE_NAME=com.buct.secondclassradar'
    printf '%s\n' 'MIPUSH_CHANNEL_ID='
    printf '%s\n' 'MIPUSH_TEMPLATE_ID='
} > "$temporary_file"

install -o root -g root -m 0600 "$temporary_file" /etc/buct-radar/radar.env
printf '%s\n' 'RADAR_ENV_READY'
