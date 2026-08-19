# 北化二课雷达基础版 Android 客户端

这是面向个人侧载的 `mobile-api-v1` Android 客户端。基础版不需要小米开发者账号、MiPush AAR、AppID、AppKey、AppSecret或正式发布签名。Debug APK 会由 Android 构建工具自动使用测试证书签名，可直接安装。

> 二课类别仅为程序候选，以学校或学院最终认定为准。

## 当前能力

- `mock`：无需服务器，使用配对码 `RADAR-DEMO` 演示完整列表、筛选、详情、二维码、海报、离线缓存和图片保存。
- `prod`：连接固定 HTTPS 服务器，支持一次性配对、Keystore 设备令牌、游标增量同步、Room 离线缓存、详情更新和受认证媒体。
- 同步：启动时立即同步，支持手动刷新，并由 WorkManager 尝试约每 15 分钟补漏。
- AI状态：向后兼容显示“等待AI / AI已复核 / AI复核失败”，并显示规则冲突、AI不确定或AI失败的人工复核原因。
- 界面：Material 3、系统明暗主题、48dp 触控目标、加载/空/错状态、稳定 LazyColumn 键和受限图片解码。

基础版不申请通知权限，不包含 MiPush，也不能保证锁屏状态下即时提醒。Android 可能延后 WorkManager；及时性最高的操作仍是打开 APP 或点击“立即同步”。

## 目录

```text
app/src/main/       API、Room、Repository、Compose UI、WorkManager
app/src/main/assets 离线演示简报
app/src/test/       不依赖真实网络的 JVM 测试
app/schemas/        Room 数据库结构快照
artwork/             APP 图标生成源图和提示词记录
docs/               服务端接入契约
verification/       模拟器验收截图，不参与运行
```

## 构建与安装

需要 Android SDK 36、Gradle Wrapper 和 JDK 17-21。Windows PowerShell：

```powershell
cd "D:\WorkSpace\Second class rader\ANDROID APP"
$env:JAVA_HOME = "C:\Program Files\Android\Android Studio\jbr"
.\gradlew.bat :app:testMockDebugUnitTest
.\gradlew.bat :app:assembleMockDebug
adb install -r .\app\build\outputs\apk\mock\debug\app-mock-debug.apk
```

安装 Mock 版后输入 `RADAR-DEMO`。它不访问真实服务器。

## 接入真实服务器

在已被忽略的 `local.properties` 中填写固定 HTTPS 根地址，必须保留末尾 `/`：

```properties
sdk.dir=C\:\\Users\\USER\\AppData\\Local\\Android\\Sdk
RADAR_API_BASE_URL=https\://radar.example.edu.cn/
```

然后执行：

```powershell
.\gradlew.bat :app:assembleProdDebug
adb install -r .\app\build\outputs\apk\prod\debug\app-prod-debug.apk
```

`prodDebug` 同样自动使用 Debug 证书签名，个人联调不需要准备 release keystore。不同电脑的 Debug 证书可能不同；若安装时出现签名不一致，先卸载旧包再安装。只有未来长期分发和原位升级时才需要妥善保存的正式签名密钥。

服务端必须按 [基础版服务端接入契约](docs/基础版服务端接入契约-mobile-api-v1.md) 实现以下接口：

- `POST /api/v1/pair`
- `GET /api/v1/briefs`
- `GET /api/v1/briefs/{id}`
- `GET /api/v1/media/{id}`

推送注册、推送回执和小米密钥均不是基础版前置条件。

## 使用与排错

- 首次打开：输入服务器管理页生成的一次性配对码。
- 首页：默认按高紧迫、A/B/C/D、发现时间排序；点击“更多”筛选公众号、五育、24 小时和高紧迫。
- 详情：空字段显示“原文未明确”；“完善中”代表服务端稍后可用更高 `revision` 更新。
- AI复核：只有服务端进入正式闸门后，APP才会随增量同步显示AI分类结果；“AI复核失败”代表需人工查看原文，不等于普通文章。
- 筛选：支持“需人工复核”，避免异常或规则/AI冲突记录被普通列表淹没。
- 离线：保留 Room 最近缓存，恢复网络后手动同步。
- 401：令牌已撤销或失效，APP 自动回到配对页。
- 地址不可达：检查 `RADAR_API_BASE_URL` 和末尾 `/`。当前个人部署使用固定公网 IP 的 HTTP 入口，`prod` 构建会在地址以 `http://` 开头时启用明文流量；恢复 HTTPS 后会自动关闭。
- 只有模拟数据：确认安装的是 `prodDebug` 而不是 `mockDebug`。

## 验证命令

```powershell
.\gradlew.bat :app:testMockDebugUnitTest :app:testProdDebugUnitTest
.\gradlew.bat :app:lintMockDebug :app:lintProdDebug
.\gradlew.bat :app:assembleMockDebug :app:assembleProdDebug
Get-FileHash .\app\build\outputs\apk\mock\debug\app-mock-debug.apk -Algorithm SHA256
```

发现速度由 FeedWe 收录、服务器采集和 Android 后台调度共同决定。基础版不能承诺微信发布后立即到达手机。

当前个人联调地址为 `http://120.48.185.50:9090/`。HTTP 不加密设备令牌和简报内容，只适用于用户明确接受该风险的个人测试部署，不应作为公开分发配置。
