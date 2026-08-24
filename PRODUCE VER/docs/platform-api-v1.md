# 一站式管理平台二课 API v1 接入文档

## 1. 接口用途

该接口向一站式管理平台提供二课雷达 APP 中的 `A 立即` 活动候选。

- 接口版本：`platform-api-v1`
- 基础地址：`http://120.48.185.50:9090`
- 数据范围：数据库中当前 `screening_layer = "A"` 的全部记录
- 时间范围：不限制发布时间或发现时间
- 数据性质：非官方活动候选，不代表学校的第二课堂认定或分值

推荐同步流程：首次调用全量接口并保存返回的 `cursor`，以后按该 cursor 调用增量接口。游标丢失、本地数据损坏或需要重新核对时，再执行一次全量同步。

## 2. 全量同步

```http
GET /api/v1/platform/second-class/activities
```

请求不需要请求体或额外请求头。

响应示例：

```json
{
  "api_version": "platform-api-v1",
  "generated_at": "2026-08-24T12:00:00+00:00",
  "cursor": 1024,
  "count": 1,
  "activities": [
    {
      "api_version": "platform-api-v1",
      "id": 123,
      "revision": 4,
      "source": {"id": 1, "name": "北化生物圈"},
      "title": "校园志愿服务活动招募",
      "original_url": "https://mp.weixin.qq.com/s/example",
      "published_at": "2026-08-24T08:00:00+08:00",
      "discovered_at": "2026-08-24T08:02:00+08:00",
      "updated_at": "2026-08-24T08:05:00+08:00",
      "brief_summary": "面向在校生招募志愿者。",
      "content_excerpt": "活动时间、地点和报名要求的正文节选。",
      "summary_origin": "ai",
      "classification_origin": "ai",
      "ai_review_state": "succeeded",
      "ai_confidence": "high",
      "review_required": false,
      "review_reason": "",
      "article_kind": "活动候选",
      "screening_layer": "A",
      "second_class_relevance": "高",
      "urgency": "中",
      "dimensions": ["德", "劳"],
      "classification_reason": "AI确认当前可以参加",
      "matched_rules": ["title:招募"],
      "activity_time": {
        "raw": "8月30日14:00",
        "normalized": "2026-08-30T14:00:00+08:00",
        "resolution": "explicit"
      },
      "registration_start": {
        "raw": "即日起报名",
        "normalized": null,
        "resolution": "partial"
      },
      "deadline": {
        "raw": "8月28日截止",
        "normalized": "2026-08-28T23:59:00+08:00",
        "resolution": "explicit"
      },
      "location": "昌平校区",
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
      "parse_error_category": "",
      "disclaimer": "所有分类和五育维度均为候选，不代表学校正式认定或分值。"
    }
  ]
}
```

全量列表中高紧迫记录优先，其余记录按 `discovered_at`、`id` 倒序。`cursor` 与本次快照属于同一数据库视图；快照生成之后发生的变化会出现在后续增量请求中。

## 3. 增量同步

```http
GET /api/v1/platform/second-class/changes?cursor=1024&limit=50
```

查询参数：

| 参数 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `cursor` | integer | `0` | 上次成功保存的 cursor，必须大于等于 0 |
| `limit` | integer | `50` | 每页变化数，范围 1～100 |

响应示例：

```json
{
  "api_version": "platform-api-v1",
  "changes": [
    {
      "sequence": 1025,
      "operation": "upsert",
      "id": 123,
      "revision": 5,
      "changed_at": "2026-08-24T12:10:00+08:00",
      "activity": {}
    },
    {
      "sequence": 1026,
      "operation": "remove",
      "id": 124,
      "revision": 3,
      "changed_at": "2026-08-24T12:11:00+08:00"
    }
  ],
  "next_cursor": 1026,
  "has_more": false
}
```

变化语义：

- `upsert`：该记录当前仍属于 A 类，`activity` 包含当前最新完整数据。
- `remove`：该记录已移出 A 类或被删除，不包含 `activity`。
- `sequence` 严格递增；同一文章可能出现多条变化。
- 空增量返回 `changes: []`，并保持 `next_cursor` 等于请求 cursor。
- `has_more = true` 时，应立即使用 `next_cursor` 请求下一页。

## 4. 媒体读取

活动的 `signup_media[].media_id` 可以用于读取服务器缓存的二维码或海报：

```http
GET /api/v1/platform/second-class/media/9001
```

成功时直接返回 `image/png`、`image/jpeg` 或 `image/webp` 二进制。媒体不存在、缓存文件缺失或对应文章当前不属于 A 类时返回 `404`。

## 5. Activity 字段

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `api_version` | string | 固定为 `platform-api-v1` |
| `id` | integer | 服务器稳定文章 ID，作为本地外部记录主键 |
| `revision` | integer | 数据版本；只用更高 revision 覆盖本地记录 |
| `source` | object | 来源 ID 和公众号名称 |
| `title` | string | 活动标题 |
| `original_url` | string | 微信原文链接 |
| `published_at` | string | 原文发布时间，带时区 ISO 8601；未知时为空串 |
| `discovered_at` | string | 服务器发现时间 |
| `updated_at` | string | 服务器最后更新时间 |
| `brief_summary` | string | 活动摘要 |
| `content_excerpt` | string | 与活动有关的正文节选，最长约 600 字符 |
| `summary_origin` | string | `rule` 或 `ai` |
| `classification_origin` | string | `rule`、`ai` 或 `pending` |
| `ai_review_state` | string | AI 复核状态 |
| `ai_confidence` | string | `high`、`medium`、`low` 或空串 |
| `review_required` | boolean | 是否仍需要人工复核 |
| `review_reason` | string | 复核原因或空串 |
| `article_kind` | string | A 类接口中正常为 `活动候选` |
| `screening_layer` | string | 固定为 `A` |
| `second_class_relevance` | string | 二课相关性候选 |
| `urgency` | string | `高`、`中`、`无` 或 `无法判断` |
| `dimensions` | array | 德、智、体、美、劳候选，可多选 |
| `classification_reason` | string | 分类理由 |
| `matched_rules` | array | 命中的规则标识 |
| `activity_time` | TimeField | 活动时间 |
| `registration_start` | TimeField | 报名开始时间 |
| `deadline` | TimeField | 报名截止时间 |
| `location` | string | 活动地点 |
| `signup_url` | string | 报名链接 |
| `signup_media` | array | 二维码或海报索引 |
| `qr_status` | string | `decoded`、`poster_fallback` 或 `missing` |
| `processing_state` | string | 服务器处理状态 |
| `source_verification` | string | 来源核验状态 |
| `parse_error_category` | string | 解析错误类别或空串 |
| `disclaimer` | string | 非官方候选声明 |

`TimeField`：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `raw` | string | 原文时间证据，客户端应优先保留 |
| `normalized` | string/null | 可靠解析后的带时区 ISO 8601；无法可靠解析时为 null |
| `resolution` | string | `explicit`、`partial`、`inferred` 或 `unknown` |

## 6. 客户端同步规则

### 首次或修复同步

1. 请求全量接口。
2. 以 `id` 为外部主键，将 `activities` 写入本地候选表。
3. 只在服务器 revision 更高时覆盖已有记录。
4. 将本地曾同步、但不在本次快照中的二课候选标记为已移出。
5. 在同一个本地数据库事务中保存候选变化和响应 cursor。

### 日常增量同步

1. 携带本地 cursor 请求增量接口。
2. 按 sequence 升序处理每条变化。
3. `upsert` 按 ID 和 revision 写入；`remove` 将外部候选标记为已移出。
4. `remove` 不得删除用户已经接受、修改或完成的个人任务。
5. 在同一个本地事务中保存本页变化和 `next_cursor`。
6. `has_more = true` 时继续请求；全部完成后等待下一次同步。

如果本地 cursor 丢失或无法确认数据完整性，重新执行全量同步，不需要猜测或构造 cursor。

## 7. 错误响应

| HTTP 状态 | 场景 |
| --- | --- |
| `200` | 请求成功，包括空快照和空增量 |
| `400` | cursor、limit 或查询参数无效 |
| `404` | 媒体不存在、文件缺失或当前不可用 |
| `500` | 服务器内部错误 |

参数错误示例：

```json
{
  "error": {
    "code": "CURSOR_INVALID",
    "message": "cursor 必须是非负整数",
    "request_id": "req_example"
  }
}
```

机器可读的完整合同见 `docs/platform-api.openapi.yaml`。
