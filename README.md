# 北京化工大学第二课堂雷达工作区

当前目录已经按“调研资料、可运行 Demo、正式版开发区”整理。

## 目录导航

- [拾课个人工作台](Task%20Desk/README.md) 可在 Windows 本地管理任务、截止日期和提醒，并从二课收件箱导入活动。双击 `Task Desk/start.bat` 启动。
- [`DEMO VER/README.md`](DEMO%20VER/README.md)：已经完成并验证的 Windows 本地 FeedWe 监测 Demo。运行入口是 `DEMO VER/start.bat`。
- [`PRODUCE VER/正式版开发指导.md`](PRODUCE%20VER/正式版开发指导.md)：正式部署到 Linux 服务器的架构、迁移步骤、安全要求和验收清单。
- `二课/`：第二课堂原始参考资料，保持原样。
- `北京化工大学第二课堂聚合监测调研报告.md`：机制与可行性调研报告。
- `开发计划.md`：早期分阶段计划，保留作历史参考；正式版以后以 `PRODUCE VER/正式版开发指导.md` 为准。

## 使用边界

- `DEMO VER` 是可运行基线；真实 `config.json`、现有 SQLite 数据和日志都保留在该目录。
- 新的服务器代码应只写入 `PRODUCE VER`，不要直接把本地 Demo 暴露到公网。
- FeedWe API Key 继续通过环境变量 `FEEDWE_API_KEY` 提供，不应写入仓库、配置文件或日志。
- 不修改调研报告、PDF、Excel或 `二课` 目录中的原始资料。

## Demo 快速启动

双击：

```text
DEMO VER\start.bat
```

启动脚本会在 `DEMO VER` 内创建 `.venv`，安装依赖并打开 `http://127.0.0.1:8765`。关闭终端窗口即停止服务。
