# APP 图标生成记录

运行时使用的 512×512 资源位于 `app/src/main/res/drawable-nodpi/ic_launcher_art.png`，新版完整源图保存在 `app-icon-image2-symmetric-source.png`，旧版源图继续保留用于回溯。Android 8.0 以上使用自适应图标裁切；`ic_radar_mark.xml` 提供相同构图的对称主题图标。

新版使用内置 Image 2 生成，提示词要点如下：

> Create a completely new, highly polished, strictly centered and symmetrical radar icon. Use two or three perfectly concentric rings with four evenly spaced cardinal openings, a coral-red dot exactly at the geometric center, and balanced cool-blue accents. Mirror-symmetric on both axes, flat vector-like geometry, full-bleed #F6F7F9 background, all important content inside the middle 62% adaptive-icon safe zone. No text, school emblem, WeChat logo, checkmark, diagonal sweep arm, 3D effect, glass blur, watermark, asymmetry, or tiny detail.

设计意图是“稳定、及时地发现活动”。中心对称构图与新版界面的克制层级一致；不使用北化校徽，避免让基础版看起来像学校官方应用。
