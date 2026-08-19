# 北化二课雷达安卓APP开发计划

> 交接对象：可独立承担安卓端开发的Codex或其他工程Agent  
> 产品名称：`北化二课雷达（非官方）`  
> 包名：`com.buct.secondclassradar`  
> 服务端接口版本：`mobile-api-v1`  
> 服务端计划：[开发计划.md](开发计划.md)

## 1. 目标与成功标准

开发一个供项目所有者个人侧载使用的原生安卓APP，在小米或Redmi手机上接收服务器简报通知，并查看：

- 活动标题、来源、摘要和正文节选；
- 活动时间、报名开始时间、截止时间和地点；
- 报名链接、标准二维码或未确认的原海报；
- A/B/C/D筛选层、紧迫性、五育候选和分类理由；
- 微信公众号原文。

及时提醒依赖MiPush，不依赖APP常驻、短周期轮询或页面保持打开。APP不计算二课分数，不把程序候选描述为学校正式认定。

## 2. 技术边界

- Kotlin、Jetpack Compose、单Activity、单`app`模块。
- `minSdk 26`，`compileSdk 36`，`targetSdk 36`，JDK 17。
- 提交Gradle Wrapper并锁定依赖版本；使用当前稳定Android Gradle Plugin。
- Room保存简报缓存和同步游标，Retrofit/OkHttp访问HTTPS API，Coil显示媒体。
- 使用中国大陆版MiPush客户端SDK；AppID、AppKey用于客户端初始化，AppSecret禁止进入安卓仓库或APK。
- WorkManager只负责低频补漏，不承担及时推送。
- 不使用Flutter、React Native、WebView主界面、Hilt、多模块架构、账号注册或后台常驻轮询。
- API令牌通过Android Keystore保护；日志、崩溃信息和截图不得输出令牌或完整RegID。

Android 16构建参考：[Android 16 SDK设置](https://developer.android.com/about/versions/16/setup-sdk)。MiPush接入参考：[小米客户端SDK指南](https://dev.mi.com/xiaomihyperos/documentation/detail?pId=1704)。

## 3. 建议工程结构

保持小型、直接的职责划分：

```text
app/src/main/java/com/buct/secondclassradar/
├─ MainActivity.kt
├─ data/
│  ├─ api/          # DTO、Retrofit接口、认证拦截器
│  ├─ db/           # Room实体和DAO
│  └─ RadarRepository.kt
├─ security/        # Keystore令牌封装
├─ push/            # MiPush注册、接收和深链
├─ ui/
│  ├─ pairing/      # 首次配对
│  ├─ brief/        # 列表和详情
│  └─ settings/     # 通知偏好、设备状态、撤销配对
└─ sync/            # 增量同步和WorkManager补漏
```

不为单一实现增加额外领域层或依赖注入框架。通过构造参数和一个小型应用容器提供Repository、数据库和API客户端。

## 4. `mobile-api-v1` 客户端契约

服务器完成前，安卓端必须先依据OpenAPI和固定fixture开发，不自行发明字段。

### 4.1 接口

| 接口 | APP行为 |
|---|---|
| `POST /api/v1/pair` | 提交一次性配对码，保存返回的设备令牌 |
| `POST /api/v1/devices/register` | 每次冷启动幂等上报`device_id`、MiPush RegID和版本 |
| `GET /api/v1/briefs` | 使用游标增量同步，可携带筛选参数 |
| `GET /api/v1/briefs/{id}` | 打开通知或详情时读取最新revision |
| `GET /api/v1/media/{id}` | 携带设备令牌读取二维码或海报 |
| `POST /api/v1/deliveries/{alert_id}/received` | 收到推送回调后幂等确认 |
| `POST /api/v1/deliveries/{alert_id}/opened` | 用户打开对应内容后幂等确认 |

除配对接口外统一使用`Authorization: Bearer <device-token>`。`401`表示令牌失效，APP清除敏感会话并返回配对页，但保留只读离线简报，直到用户明确清除本地数据。

### 4.2 简报模型

客户端模型必须覆盖：

```text
id, revision
source, title, original_url
published_at, discovered_at, updated_at
brief_summary, content_excerpt, summary_origin
article_kind, screening_layer, second_class_relevance, urgency
dimensions, classification_reason, matched_rules
activity_time, registration_start, deadline, location
signup_url, signup_media, qr_status
processing_state, source_verification, parse_error_category
```

时间对象含`raw`、`normalized`、`resolution`。界面优先显示`raw`；字段为空时显示“原文未明确”，不得显示成“无”或使用文章发布时间补位。

媒体对象由服务器返回受认证的`media_id`、用途和显示顺序。客户端不得把任意外部URL拼接到媒体接口。

## 5. 页面与交互规范

### 5.1 首次配对页

- 服务器地址通过构建配置固定为HTTPS地址，不在普通设置中接受任意HTTP服务器。
- 用户输入管理员页面生成的一次性配对码。
- 配对成功后生成并持久化随机`device_id`，保存设备令牌，再注册当前MiPush RegID。
- 区分并中文显示：地址不可达、证书错误、配对码错误、配对码过期、已被使用、服务器版本不兼容。
- 不在界面、Toast或日志中显示完整令牌和RegID。

### 5.2 简报首页

- 顶部显示最近同步时间和服务器/推送状态。
- 默认排序：高紧迫A层、其他A层、B层、C/D层；同组按发现时间倒序。
- 卡片显示来源、标题、A/B/C/D、紧迫性、报名开始、截止时间和五育候选。
- 支持来源、筛选层、五育、24小时内发现和仅高紧迫筛选。
- 下拉刷新触发增量同步，不重置游标，不重复插入本地数据。
- 固定显示：“二课类别仅为程序候选，以学校或学院最终认定为准。”

### 5.3 活动详情页

- 显示摘要、正文节选、活动时间、报名开始、截止、地点、报名链接和分类理由。
- `processing_state`为`DISCOVERED`或`FETCHING`时显示“正文正在完善”，短暂查询最新revision；超时后停止自动刷新并提供手动重试。
- `qr_status=decoded`时显示标准二维码裁剪图，支持放大、保存和复制/打开经验证的HTTP或HTTPS链接。
- `qr_status=poster_fallback`时展示最多3张原海报，明确标注“未自动确认二维码，请自行核对海报”。
- `qr_status=missing`时只显示报名链接或“原文未提供可识别报名图片”。
- APP不得自动打开二维码结果，不执行非HTTP/HTTPS scheme。
- “打开微信公众号原文”使用系统浏览器或微信可处理的外部Intent，不在WebView内复制全文。

### 5.4 设置与诊断页

- 显示APP版本、API版本、设备注册状态、最近同步和最近一次MiPush注册结果。
- 可关闭“普通发现”通知；“紧急活动”单独管理。金标准达标前首次安装默认两者都开启。
- 提供重新注册推送、重新同步和解除配对；解除配对先调用服务器撤销，失败时要求用户确认是否仅清除本地令牌。
- 诊断信息只显示错误类别和时间，不显示秘密值。

## 6. 通知与MiPush行为

### 6.1 通知渠道

- `urgent_activity`：A层高紧迫活动，较高提醒级别。
- `new_post`：其他A/B/C/D发现，默认提醒但允许用户关闭。

MiPush控制台的消息分类、`channel_id`和模板必须与APP渠道一一对应。通知文案明确区分“紧急活动”“活动候选”“需点开确认”“新文章发现”，不得把C/D内容称为可参加活动。

### 6.2 推送载荷

客户端只依赖以下小字段定位内容：

```json
{
  "api_version": "mobile-api-v1",
  "brief_id": 123,
  "alert_id": 456,
  "event_type": "discovery",
  "revision": 1
}
```

收到推送后：

1. 校验接口版本和数值字段；无效载荷不崩溃、不发网络请求。
2. 若SDK回调允许，幂等发送`received`确认。
3. 通知点击深链到`brief/{id}`，先展示Room缓存，再拉取详情。
4. 详情成功打开后发送`opened`确认。
5. 重复载荷使用`alert_id`去重，不重复显示本地通知。

APP每次冷启动都读取最新RegID并调用设备注册接口，处理重装或清除数据导致的RegID变化。MiPush初始化失败不得阻止APP查看简报；界面标红并保留FeedWe邮件兜底提示。

## 7. 本地数据、同步与安全

### 7.1 Room缓存

- 以`brief_id`为主键，只有服务器`revision`更高时更新内容。
- 单独保存同步游标、最后成功时间和已处理`alert_id`。
- 保留最近简报供离线查看；第一版不实现复杂可配置保留策略。
- 数据库迁移必须有测试，不允许破坏已有配对和缓存。

### 7.2 增量同步

- APP启动、收到推送、用户下拉刷新和低频WorkManager任务均调用同一Repository同步方法。
- 单次只允许一个同步任务；其余调用共享结果，避免并发重复请求。
- 游标只在整批事务写入成功后推进。
- 网络中断保留旧数据并显示“离线内容”，恢复后从原游标续传。
- WorkManager只做数小时级补漏，不宣称为及时提醒通道。

### 7.3 秘密与链接

- 设备令牌使用Android Keystore生成的密钥加密保存。
- release构建禁用敏感网络日志；debug日志也必须遮蔽Authorization、RegID和完整响应正文。
- 只允许HTTPS生产地址；debug模拟服务可显式使用本机测试配置。
- 报名和二维码解码链接只允许用户明确点击后打开；非HTTP/HTTPS内容只允许复制并提示风险，不直接执行。

## 8. 开发里程碑

### APP里程碑1：可重复构建和模拟数据

- 创建单模块Compose工程、Gradle Wrapper和中文README。
- 固定包名、SDK级别、JDK版本和依赖版本。
- 建立`mock`与`prod`构建变体；`mock`使用本地fixture展示所有页面状态。
- 不加入真实服务器地址、签名密码或小米秘密。

门禁：干净开发机安装JDK 17和Android SDK 36后，可按README执行单条Gradle命令生成debug APK；mock APK离线可演示配对成功、A/B/C/D、二维码、海报兜底和错误状态。

### APP里程碑2：配对、API和Room

- 实现一次性配对、Keystore令牌、设备注册、Retrofit接口和Room缓存。
- 实现游标增量同步、revision更新和离线读取。
- 通过MockWebServer覆盖认证、分页、网络错误和服务器错误。

门禁：令牌不出现在日志或明文偏好文件；重复同步不重复入库；离线重启仍能查看缓存；`401`正确回到配对状态。

### APP里程碑3：简报UI

- 完成首页、筛选、详情、二维码放大、海报降级、原文跳转和设置页。
- 所有缺失、解析中、冲突和失败状态使用明确文案。
- 加入非官方候选声明和无障碍content description。

门禁：手机字号放大、深色模式、长标题、空字段和多张海报不遮挡主要操作；截图验收覆盖主要状态。

### APP里程碑4：MiPush和深链

- 集成中国大陆版MiPush SDK和两个通知渠道。
- 实现RegID更新、推送去重、收到/打开确认和通知深链。
- 增加SDK包装接口，单元测试使用fake，不依赖真实小米网络。

门禁：无MiPush凭据时工程仍可构建和运行；假推送能稳定打开指定详情；重复`alert_id`不重复通知；AppSecret扫描结果为空。

### APP里程碑5：真机、发布与交付

- 在小米或Redmi真机验证亮屏、锁屏、后台、划掉APP、Wi‑Fi和移动网络。
- 生成个人侧载的签名release APK，签名文件和密码置于仓库外。
- 输出APK SHA-256、安装升级、通知授权、停止、清除数据和排错说明。

门禁：20次联网测试推送至少18次在60秒内显示，且没有重复通知；记录供应商接受、设备收到、打开三个时间点。未达到时不得宣称可靠及时送达，继续保留FeedWe邮件兜底。

## 9. 自动化测试清单

### JVM与Repository测试

- DTO反序列化、未知可选字段和接口版本不兼容。
- 配对成功、错误、过期、复用和`401`。
- 游标分页、同ID同revision、同ID高revision和事务失败。
- 筛选、紧迫性排序、缺失时间和原始时间展示。
- 推送载荷校验、重复`alert_id`、收到和打开幂等。
- 非HTTP/HTTPS二维码内容不自动执行。

### Compose UI测试

- 配对页、简报空态、离线状态和服务器异常。
- A/B/C/D卡片、五育多标签和长标题。
- `decoded`二维码、`poster_fallback`、`missing`三种媒体状态。
- 正文解析中、来源冲突、字段缺失和原文按钮。
- 通知深链冷启动与已运行状态。

### 真机验收

- Android通知权限允许、拒绝后恢复。
- MiPush首次注册、重装后RegID变化和手动重新注册。
- APP前台、后台、被划掉和锁屏通知。
- Wi‑Fi、移动网络、短暂离线恢复和服务器重启。
- debug升级release前先确认签名兼容；不可兼容时在README明确需要卸载。

## 10. Agent交付物

APP Agent必须交付：

- 完整Android Studio工程及Gradle Wrapper；
- 中文README，包括环境、构建、mock演示、真机安装、MiPush配置和排错；
- 可安装debug APK；具备外部签名材料时交付release APK；
- APK SHA-256和构建命令；
- 单元测试、Compose UI测试及结果摘要；
- mock API数据，覆盖正常、解析中、二维码、海报兜底、离线和错误状态；
- MiPush真机测试记录模板和实际结果；
- 未完成项、外部阻塞和安全边界清单。

不得提交：`local.properties`、keystore、签名密码、设备令牌、真实RegID、服务器AppSecret、FeedWe Key或含秘密的日志。

## 11. 与服务器Agent的交接门禁

安卓Agent可以在OpenAPI完成前搭建工程和mock UI，但不得自行冻结生产DTO。正式联调必须满足：

1. 服务端提供`mobile-api-v1` OpenAPI、成功fixture和错误fixture。
2. 安卓端契约测试全部通过。
3. 服务端提供测试HTTPS地址、一次性配对码和可撤销测试设备。
4. 小米控制台已创建包名`com.buct.secondclassradar`对应应用，并提供AppID/AppKey；AppSecret只交付服务器Agent。
5. 消息分类、`channel_id`和模板已获批或明确处于测试环境。
6. 两端共同验证RegID更新、发现提醒、分类升级、媒体认证和送达确认。

任何接口变化先更新OpenAPI和fixture，再分别更新服务端和APP；不得通过聊天约定未记录字段。

## 12. AI二阶段边界

APP不直接调用AI API，也不持有AI Key。服务器未来返回AI摘要或字段候选时：

- 使用现有`brief_summary`、`summary_origin`和时间对象，不新增一套平行页面；
- 明确显示“AI候选”及证据状态，不覆盖原文明确字段；
- AI失败、禁用或尚未完成时继续展示规则结果；
- AI不得决定是否接收通知、来源是否可信或二维码是否有效。

## 13. 外部前置材料与明确不做

真实联调需要：Android Studio、JDK 17、Android SDK 36、小米或Redmi真机、小米开发者账号、AppID/AppKey、获批通知配置、服务器HTTPS地址和一次性配对码。

第一版明确不做：

- Google FCM及其他厂商推送；
- Google Play或应用商店公开发布；
- 多用户账号、公开注册和社交功能；
- 后台常驻轮询或保活黑科技；
- APP直接抓取微信、FeedWe或公众号页面；
- APP端OCR、AI分类或二维码猜测；
- 自动报名、自动打开二维码或自动执行外部scheme。
