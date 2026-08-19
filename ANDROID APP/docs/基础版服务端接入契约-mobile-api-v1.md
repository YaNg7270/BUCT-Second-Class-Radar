# 基础版服务端接入契约：mobile-api-v1

## 给服务端开发对话的结论

请以本文为 Android 基础版客户端的冻结契约，实现并测试 `mobile-api-v1`。客户端当前不使用 MiPush，不调用设备推送注册和送达回执。服务端只需完成配对、增量简报、单条详情和受认证媒体，即可与 APP 联调。

客户端源码位置：

- API DTO：`app/src/main/java/com/buct/secondclassradar/data/api/RadarApi.kt`
- 同步逻辑：`app/src/main/java/com/buct/secondclassradar/data/RadarRepository.kt`
- 数据映射：`app/src/main/java/com/buct/secondclassradar/data/BriefMappers.kt`
- Mock 示例：`app/src/main/assets/mock_briefs.json`

## 1. 运行边界

- 根地址在 APK 构建时固定，例如 `https://radar.example.edu.cn/`，必须使用有效 HTTPS 证书。
- APP 启动和手动刷新时同步；WorkManager 尝试约每 15 分钟补漏，但系统可能延后。
- APP 每次列表请求最多取 50 条，每轮最多连续取 5 页，剩余积压在下次同步继续。
- Room 以 `brief.id` 为主键，仅在服务器 `revision` 更高时覆盖本地记录。
- 当前没有删除墓碑协议。已下发文章不要从 API 中消失；需撤回时增加 `revision`，并用明确处理状态和说明更新原记录。

## 2. 通用协议

除配对请求外，所有接口必须校验：

```http
Authorization: Bearer <device_token>
X-Radar-API-Version: mobile-api-v1
Accept: application/json
```

配对请求同样携带 `X-Radar-API-Version`，但不携带 Bearer 令牌。JSON 使用 UTF-8。服务器不得记录配对码、明文设备令牌、完整正文或媒体内容。Native APP 不需要 CORS。

建议统一错误体：

```json
{
  "error": {
    "code": "PAIR_CODE_INVALID",
    "message": "配对码无效、已过期或已使用",
    "request_id": "req_01"
  }
}
```

状态码：参数错误 `400`，令牌缺失或失效 `401`，无权读取资源 `403`，不存在 `404`，游标失效 `409`，限流 `429`，服务异常 `500/503`。`401` 会使 APP 清除本机令牌并返回配对页。

## 3. 一次性配对

### `POST /api/v1/pair`

请求：

```json
{
  "pairing_code": "8H2K-7PQM",
  "device_id": "APP生成并持久化的随机标识"
}
```

成功响应 `200`：

```json
{
  "api_version": "mobile-api-v1",
  "device_token": "只在本次响应返回的高熵令牌"
}
```

要求：配对码一次使用、短时有效；设备令牌至少 256 bit 随机，数据库只保存哈希，支持管理页撤销。重复使用配对码返回 `401`。不要建立账号注册系统。

## 4. 增量简报列表

### `GET /api/v1/briefs`

查询参数：

| 参数 | 类型 | 规则 |
|---|---|---|
| `cursor` | string? | 不透明续传游标；首次请求省略 |
| `limit` | integer | APP 当前发送 50，服务端限制 1-100 |
| `source` | string? | 公众号显示名称 |
| `screening_layer` | string? | `A/B/C/D` |
| `dimension` | string? | `德/智/体/美/劳` |
| `within_24h` | boolean? | 按 `discovered_at` 判断 |

基础版目前在本机执行筛选，正常同步只发送 `cursor` 和 `limit`；服务端仍应保留上述筛选能力，便于后续扩展。

响应：

```json
{
  "api_version": "mobile-api-v1",
  "briefs": [],
  "next_cursor": "opaque-high-water-cursor",
  "has_more": false
}
```

### 游标硬性规则

1. `next_cursor` 在每个成功响应中都必须是非空字符串，包括空结果和最后一页。
2. `next_cursor` 表示本页写入成功后的高水位位置；APP 会在保存本页数据后持久化它。
3. `has_more=true` 时，`next_cursor` 必须与请求游标不同，并能读取下一页。
4. `has_more=false` 表示当前已追平；下次用该高水位游标只返回此后新增或升版的数据。
5. 排序必须稳定，建议基于 `(updated_at, id)`；游标应签名或不可伪造，不要暴露裸 SQL offset。
6. 过期或无法解析的游标返回 `409 CURSOR_INVALID`，不得静默退回全量历史。
7. 某条可见字段发生变化时必须递增 `revision` 并更新时间，使其再次出现在增量流中。

这一组 `next_cursor + has_more` 语义是基础版为避免反复全量下载新增的冻结要求，服务端旧计划中的“可空 next_cursor”需要据此调整。

## 5. 简报 DTO

完整示例：

```json
{
  "id": 101,
  "revision": 3,
  "source": {"id": 1, "name": "北化生物圈"},
  "title": "志愿者招募活动",
  "original_url": "https://mp.weixin.qq.com/s/example",
  "published_at": "2026-08-09T08:30:00+08:00",
  "discovered_at": "2026-08-09T08:31:12+08:00",
  "updated_at": "2026-08-09T08:32:40+08:00",
  "brief_summary": "面向在校生招募志愿者，名额有限。",
  "content_excerpt": "原文中与参加条件、时间和地点有关的正文节选。",
  "summary_origin": "rule",
  "classification_origin": "rule",
  "ai_review_state": "disabled",
  "ai_confidence": "",
  "review_required": false,
  "review_reason": "",
  "article_kind": "活动候选",
  "screening_layer": "A",
  "second_class_relevance": "高",
  "urgency": "高",
  "dimensions": ["德", "劳"],
  "classification_reason": "出现招募、名额和报名时间",
  "matched_rules": ["title:招募", "body:名额有限"],
  "activity_time": {
    "raw": "8月10日14:00",
    "normalized": "2026-08-10T14:00:00+08:00",
    "resolution": "explicit"
  },
  "registration_start": {
    "raw": "8月9日12:00开放报名",
    "normalized": "2026-08-09T12:00:00+08:00",
    "resolution": "explicit"
  },
  "deadline": {
    "raw": "报满即止",
    "normalized": null,
    "resolution": "partial"
  },
  "location": "北京化工大学昌平校区",
  "signup_url": "https://example.edu.cn/signup",
  "signup_media": [
    {
      "media_id": 9001,
      "role": "qr",
      "display_order": 0,
      "decoded_url": "https://example.edu.cn/signup"
    }
  ],
  "qr_status": "decoded",
  "processing_state": "CLASSIFIED",
  "source_verification": "verified",
  "parse_error_category": ""
}
```

字段约束：

- `id` 为稳定正整数；`revision >= 1`。
- `source.name` 使用配置中的准确公众号名称：`北化生物圈`、`北化化工`、`学在材院`，后续公众号同样返回稳定显示名称。
- 三个顶层时间使用带时区 ISO 8601。无法取得时返回空字符串，不得伪造。
- `activity_time`、`registration_start`、`deadline` 必须保留 `raw` 原文证据。无法可靠解析时 `normalized=null`；不得用文章发布时间替代报名开始时间。
- `screening_layer` 只允许 `A/B/C/D`；`dimensions` 只允许 `德/智/体/美/劳`，可多选或空数组。
- `signup_url`、`decoded_url` 和 `original_url` 只允许有效 `http/https`。
- `qr_status` 使用 `decoded`、`poster_fallback` 或 `missing`。未确认标准二维码时不得返回 `decoded`。
- `processing_state` 至少支持 `DISCOVERED`、`FETCHING`、`CLASSIFIED`、`PARSE_FAILED`。从处理中变为完整记录时递增 `revision`。
- `classification_origin` 为 `rule/ai/pending`；`ai_review_state` 为 `disabled/pending/running/retry_wait/succeeded/failed`；`ai_confidence` 为空或 `high/medium/low`。新增字段必须保持旧服务端响应可解析。
- `review_required=true` 表示必须人工查看原文；`review_reason` 只允许 `rule_ai_conflict`、`ai_uncertain`、`ai_failed` 或空字符串。
- 所有可选字符串返回 `""`，数组返回 `[]`，不要返回类型不稳定的对象、数字或字符串化 JSON。

## 6. 单条详情

### `GET /api/v1/briefs/{id}`

返回一个与列表相同结构、但内容为当前最新 `revision` 的 DTO。不存在或该设备无权读取时返回 `404`，不要泄漏资源是否属于其他设备。详情请求同样需要 Bearer 令牌。

## 7. 受认证媒体

### `GET /api/v1/media/{id}`

- 只返回数据库中已关联到简报的缓存图片，不接受外部 URL 参数，不充当任意代理。
- 校验 Bearer 令牌和媒体可见性。
- 成功返回 `image/png`、`image/jpeg` 或 `image/webp`，建议单文件不超过 10 MB，最长边不超过 4096 px。
- 支持 `ETag` 和 `Cache-Control: private`；错误返回 JSON，不返回 HTML 登录页。
- 二维码裁剪图和海报均保持可读，不在服务端输出 Cookie、微信登录信息或敏感 EXIF。

## 8. 服务端实现与联调顺序

1. 先实现内存或测试数据库版本的配对、列表、详情和媒体。
2. 提供一组可重复 fixture：空列表、A 层紧急、B 层待确认、C 层结果、D 层普通、解析中、二维码、海报兜底、无报名图片。
3. 用真实 Flask 测试客户端验证请求头、401、游标推进、`has_more` 多页、同 ID 高 `revision` 更新和媒体鉴权。
4. 再接入 Collector 和 SQLite/WAL；采集失败不得破坏已有 API 数据。
5. 最后部署 Nginx/HTTPS，Gunicorn 只监听 `127.0.0.1`。

基础版不要求实现：

- `POST /api/v1/devices/register`
- `POST /api/v1/deliveries/{alert_id}/received`
- `POST /api/v1/deliveries/{alert_id}/opened`
- MiPush、通知模板、AppID/AppKey/AppSecret

这些能力未来可作为兼容扩展加入，不能改变本文已有字段或游标语义。

## 9. 联合验收清单

- [ ] 干净数据库可生成一次性配对码并成功换取令牌。
- [ ] 已使用、过期和错误配对码均失败，日志没有明文秘密。
- [ ] 首次列表、空增量和多页增量始终返回非空 `next_cursor`。
- [ ] `has_more=true` 的游标严格前进；无重复页和死循环。
- [ ] 同 ID 同 revision 不改变 APP 缓存；更高 revision 更新详情。
- [ ] 401 使 APP 回到配对页，网络失败仍显示 Room 缓存。
- [ ] 二维码和海报只能通过带令牌的媒体接口读取。
- [ ] 时间缺失时为空，未使用文章发布时间冒充报名开始。
- [ ] FeedWe 到达、服务器入库、APP 发现三段延迟分别记录。
- [ ] Mock 与 prod 的 DTO 可由同一客户端解析测试通过。

满足以上项目后，配置 `RADAR_API_BASE_URL`，构建 `prodDebug`，即可开始个人真机联调；无需小米平台材料或正式 release keystore。
