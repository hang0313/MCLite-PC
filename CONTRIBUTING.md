# 贡献指南

感谢你对 MCLite 启动器的关注！欢迎通过 issue 反馈问题、提交 Pull Request 一起改进。

## 报告问题

提交 issue 前请先搜索是否已有相同问题。描述问题时尽量包含：

- 操作系统与版本（`Win + R` → `winver`）
- 复现步骤
- 报错日志（运行日志面板里的内容）

## 提交代码

1. Fork 本仓库并 clone 到本地。
2. 新建分支：`git checkout -b feature/xxx`。
3. 开发时用 `python launcher.py` 本地调试。
4. 保持代码风格与现有代码一致（4 空格缩进、中文注释、Type Hints）。
5. 提交信息清晰，说明改动目的。
6. 推送到你的 Fork 并发起 Pull Request。

## 编码约定

- **核心启动器零第三方依赖**：`launcher.py` 与 `core/` 只允许使用 Python 标准库。
- 新增 API 时在 `launcher.py` 的 `Handler` 中注册路由，并保持 JSON 返回结构统一（`{"ok": true, ...}` / `{"ok": false, "error": "..."}`）。
- 网络请求统一走 `core/net.py` 的工具函数，保证下载都带校验与断点续传。
- 不要提交 `data/` 目录下的运行数据（账号令牌、下载的 Java 运行时等）。

## 需要注意的安全点

- 微软正版登录的 `client_id` 由用户自己配置，**不要**在代码里硬编码任何应用 ID 或密钥。
- 整合包安装必须保持路径穿越防护（拒绝 `..` 与绝对路径），改动 `core/modpack.py` 时务必完整回归测试。

## 致谢

所有贡献者将列在版本说明中，感谢每一位参与的朋友 ❤️
