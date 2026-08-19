# -*- coding: utf-8 -*-
"""北京化工大学第二课堂雷达 —— Linux 正式版核心包。

按《正式版开发指导.md》拆分：config / db / feedwe / article / classify /
collector / web。本机（Windows）可完整运行与测试；systemd/Nginx/Gunicorn
仅作为 Linux 部署产物提供。
"""

__version__ = "0.1.0"
RADAR_VERSION = __version__


class RadarError(RuntimeError):
    """雷达领域错误：配置、网络、解析、数据库等。"""


class FeedWeAuthError(RadarError):
    """FeedWe 401：密钥无效。按指导书 §5.2 立即告警、不做无限重试。"""
