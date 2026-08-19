#!/bin/sh
set -eu

# 升级已有服务器：保留现有环境变量，只补充稳定的游标签名密钥。
environment_file="/etc/buct-radar/radar.env"
test -f "$environment_file"

current="$(sed -n 's/^RADAR_CURSOR_SECRET=//p' "$environment_file" | head -n 1)"
if [ -n "$current" ]; then
    printf '%s\n' 'RADAR_CURSOR_SECRET_ALREADY_PRESENT'
    exit 0
fi

umask 077
cursor_secret="$(openssl rand -hex 32)"
temporary_file="$(mktemp /etc/buct-radar/radar.env.XXXXXX)"
trap 'rm -f "$temporary_file"' EXIT

awk -v secret="$cursor_secret" '
    BEGIN { replaced = 0 }
    /^RADAR_CURSOR_SECRET=/ {
        print "RADAR_CURSOR_SECRET=" secret
        replaced = 1
        next
    }
    { print }
    END {
        if (!replaced) print "RADAR_CURSOR_SECRET=" secret
    }
' "$environment_file" > "$temporary_file"

install -o root -g root -m 0600 "$temporary_file" "$environment_file"
printf '%s\n' 'RADAR_CURSOR_SECRET_READY'
