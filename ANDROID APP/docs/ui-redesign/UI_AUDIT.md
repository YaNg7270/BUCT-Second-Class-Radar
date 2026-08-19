# UI/UX 审计

## 重构前问题

- 首页用多个同权重卡片和一排独立筛选胶囊表达信息，层级分散，用户需要反复扫视才能判断“今天有什么、哪个最急”。
- 卡片边框、顶部色条和状态色同时存在，视觉噪声偏高；原始颜色常量分散在页面代码中，浅色/深色语义不完全一致。
- 首页、详情、配对和设置集中在较大的 `Screens.kt` 中，首页状态派生与展示耦合，不利于定位重组和滚动成本。
- 重要操作虽然可用，但刷新、设置、筛选的触控形态不统一；状态标签和辅助文字的无障碍语义不足。

## 已实施方向

- 首页改为“大标题导航 → 今日概览 → 同步状态 → A/B/C/D 分段选择 → 简报列表”的单一阅读流。
- 将三个概览数字合并为一个连续表面；高级筛选移入底部面板，降低首页常驻控件密度。
- 简报卡片改为无描边、无顶部色条的内容表面，以紧迫度徽标、标题、关键时间和来源形成稳定层级。
- 新增语义颜色、间距、圆角、层级和动效 token；深色模式不再依赖页面内硬编码颜色。
- 首页拆到 `HomeScreen.kt`，筛选和概览计算进入不可变 `HomeUiState`；业务模型、Room、网络、配对和同步流程未改动。
- 点击区域保持至少 48dp，图标带可读 `contentDescription`；在 API 36 模拟器验证了浅色、深色和 130% 字号。

## 边界

本次借鉴 Apple 的清晰层级、克制材料和内容优先原则，但仍使用 Android Material 3、系统字体、系统返回行为、底部面板和 Compose 语义，不复制 iOS 控件。没有增加模糊/玻璃渲染依赖，也没有改变数据契约或二课判断逻辑。

参考：[Apple Design Resources](https://developer.apple.com/design/resources/)、[Materials](https://developer.apple.com/design/human-interface-guidelines/materials)、[Typography](https://developer.apple.com/design/human-interface-guidelines/typography)、[Accessibility](https://developer.apple.com/design/human-interface-guidelines/accessibility/)。
