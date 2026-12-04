# 北化第二课堂雷达（PRODUCE VER）

这是可部署的 Linux 服务器版本：FeedWe 每 15 秒轮询，发现文章后先持久化并入提醒队列，再补正文、候选分类、活动字段和报名图片。`mobile-api-v1` 为安卓端提供配对、增量简报、受认证媒体和送达回执；`platform-api-v1` 为一站式管理平台提供 A 类活动全量快照、持久增量和媒体。所有分类均为非官方候选，不计算二课分数。

## 当前能力

- 单实例 Collector、SQLite/WAL、跨周期正文补偿和持久化健康心跳；
- A/B/C/D 筛选、24 条人工正例提醒覆盖及 T070/T164/T167 边界回归；
- 报名开始/活动/截止时间的原文值与显式年份规范化；
- 微信图片域名白名单、标准 QR 确定性识别、最多 3 张海报降级；
- 一次性配对码、设备令牌哈希、撤销、游标增量同步和 `revision`；
- A 类活动公开全量快照、增量 `upsert/remove` 和持久化 sequence；
- MiPush RegID 定向队列及 `QUEUED → PROVIDER_ACCEPTED → DEVICE_RECEIVED → OPENED` 审计；
- 独立 `radar-ai` 进程、SQLite 持久队列、原文证据校验、有限重试和影子评估；正式提醒闸门需人工验收后才启用。
- `ai-review-v2`使用稳定段落ID取回原文证据；三个目标公众号的所有已验证文章均进入AI，规则只决定处理优先级。
- 规则/AI冲突、AI不确定和最终失败统一进入可见人工复核状态，不再静默归档。

## Windows 离线验证

```powershell
cd "PRODUCE VER"
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
$env:PYTHONPATH="src"
.\.venv\Scripts\python.exe scripts\preflight.py
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

普通测试不访问 FeedWe 或 MiPush。可选真实 FeedWe 只读冒烟测试：

```powershell
$env:RADAR_RUN_FEEDWE_SMOKE="1"
.\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_smoke.py" -v
```

一站式管理平台接入说明见 `docs/platform-api-v1.md`，机器可读合同见 `docs/platform-api.openapi.yaml`。

## 采集入口与手工导入

- **自动发现**使用 FeedWe 的今日和历史列表，历史补漏有分页上限。两种列表统一为文章链接、标题、公众号、发布时间和外部 ID，并按配置筛选启用来源。历史页格式异常会报错。
- **正文采集**接收已知的公开微信文章链接。抓不到正文时保留已发现的文章，按现有策略补偿；正文来源冲突时继续保留核验结果。
- **手工导入**使用正文里的公众号证据，只接受启用的活动来源。它可在 FeedWe 未配置、停用或 401 时运行。已存在的同一规范化链接复用原记录，未完成正文的记录可以补齐。无法获取公开正文、来源无法核验时，导入返回失败。

从本目录试用，使用独立 SQLite 路径，避免与运行中的 Collector 争用单实例锁。

```powershell
$env:PYTHONPATH = 'src'
$env:RADAR_AI_MODE = 'enforce'
$runDir = Join-Path $env:TEMP ('radar-import-' + [guid]::NewGuid().ToString('N'))
$env:RADAR_DATA_DIR = $runDir
$env:RADAR_MEDIA_DIR = Join-Path $runDir 'media'
.\.venv\Scripts\python.exe -m radar.collector --config config.example.json --db (Join-Path $runDir 'radar.db') --log (Join-Path $runDir 'collector.log') --import-url 'https://mp.weixin.qq.com/s/替换为文章ID'
```

正式运行与手工导入共用数据库目录锁。导入在 `enforce` 模式下只将验证后的文章交给 AI 队列，正式活动简报仍由现有审核流程产生。

## Ubuntu 部署模型

首版采用“完整发布目录”，不依赖 editable install 或不完整 wheel：

1. 将本目录上传到 `/opt/buct-radar`，不要上传 `.venv`、`config.json`、数据库、日志、备份和任何密钥。
2. 创建无登录用户 `radar`，并创建 `/var/lib/buct-radar`、`/var/log/buct-radar`、`/var/backups/buct-radar`。
3. 在服务器创建 `.venv` 并安装 `requirements.txt`；复制 `config.example.json` 为 `config.json`。
4. 创建 `/etc/buct-radar/radar.env`，权限必须为 `600`：

```dotenv
FEEDWE_API_KEY=
RADAR_ADMIN_TOKEN=替换为随机高强度令牌
RADAR_CURSOR_SECRET=替换为随机高强度且长期稳定的游标签名密钥
RADAR_DATA_DIR=/var/lib/buct-radar
RADAR_LOG_DIR=/var/log/buct-radar
RADAR_BACKUP_DIR=/var/backups/buct-radar
RADAR_MEDIA_DIR=/var/lib/buct-radar/media
MIPUSH_APP_SECRET=
MIPUSH_PACKAGE_NAME=com.buct.secondclassradar
MIPUSH_CHANNEL_ID=
MIPUSH_TEMPLATE_ID=
DEEPSEEK_API_KEY=
RADAR_AI_MODE=off
RADAR_AI_MODEL=deepseek-v4-flash
RADAR_AI_TIMEOUT_SECONDS=20
RADAR_AI_MAX_INPUT_CHARS=24000
RADAR_AI_MAX_ATTEMPTS=3
```

首次部署可用 `sudo /opt/buct-radar/deploy/initialize-server-env.sh` 生成上述文件和随机管理令牌；重复执行会轮换令牌并清空外部服务密钥，因此不要把它当作普通重启命令。

从旧版本升级时使用 `sudo /opt/buct-radar/deploy/ensure-cursor-secret.sh`，它只补充游标签名密钥，不改动 FeedWe、管理或小米配置。该密钥一旦供 APP 使用后不得随意轮换，否则旧游标会按契约返回 `409 CURSOR_INVALID`。

5. 安装 `deploy/systemd/` 下的 Collector、Web、AI、Push 与备份单元。Collector、Web 和备份定时器可先启用；AI 首次必须使用 `RADAR_AI_MODE=shadow`，取得小米 AppSecret、获批 channel/template 后再启用 Push 服务。
6. Gunicorn 只监听 `127.0.0.1:8765`。确认 80/443 未被占用并配置真实域名/证书后，才启用 `deploy/nginx/radar.conf`。

未配置 `FEEDWE_API_KEY` 时 Collector 保持运行并显示“等待API密钥”，不发送网络请求；配置后重启 Collector。未配置 MiPush 时不要启动 `radar-push.service`。

未配置 `DEEPSEEK_API_KEY` 时 `radar-ai` 保持等待且不调用网络。`shadow`只保存评估记录；当前生产使用`enforce`。密钥只写入 `/etc/buct-radar/radar.env`，文件权限保持 `600`。

当前来源清单固定为四项：`北化生物圈`、`北化化工`、`学在材院`为启用的简报目标；`央视新闻`显式停用，仅保留为历史控制源。不会为未订阅学院创建占位来源。FeedWe Key 缺失时显示“等待API密钥”且不累计失败；Key 返回 401 时进入 10 分钟授权冷却，Web、历史简报、配对和备份继续服务。

## 操作与验证

```bash
sudo -u radar /opt/buct-radar/.venv/bin/python /opt/buct-radar/scripts/preflight.py
sudo systemctl enable --now radar-collector radar-web radar-ai
curl --fail http://127.0.0.1:8765/healthz
sudo journalctl -u radar-collector -u radar-web -u radar-ai --since "10 minutes ago"
```

本机测试服务器可用 SSH 隧道访问，避免开放 8765：

```powershell
ssh -N -L 8765:127.0.0.1:8765 my-ubuntu
```

打开管理页后输入 `RADAR_ADMIN_TOKEN`，可立即刷新或生成 10 分钟有效的一次性 APP 配对码。管理令牌只保留在当前页面内存，不写入浏览器持久存储。

每日备份：

```bash
sudo systemctl enable --now radar-backup.timer
sudo systemctl start radar-backup.service
sudo systemctl status radar-backup.service radar-backup.timer
```

部署后的认证链路自检（不会显示管理令牌、配对码或设备令牌）：

```bash
sudo /opt/buct-radar/deploy/run-live-loopback-check.sh
```

导出影子复核表供人工标注：

```bash
sudo -u radar /opt/buct-radar/.venv/bin/python \
  /opt/buct-radar/scripts/export-ai-shadow.py \
  --db /var/lib/buct-radar/radar.db \
  --output /var/lib/buct-radar/ai-shadow-review.csv
```

## 接口与边界

- 机器契约：[docs/mobile-api.openapi.yaml](docs/mobile-api.openapi.yaml)
- Android 基础版契约已适配：非空签名游标、`has_more`、来源对象、报名媒体字段、配对 `device_id` 和结构化错误。
- 安卓模拟响应：`docs/fixtures/`
- 开发门禁：[开发计划.md](开发计划.md)

发现速度取决于 FeedWe 收录；本系统不能保证微信发布后立即发现。MiPush“供应商接受”也不等于设备已收到，实际及时性必须按 FeedWe、本地发现、供应商接受、设备收到和用户打开分别记录。
