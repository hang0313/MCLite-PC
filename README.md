# MCLite 启动器

一个开源的《我的世界》(Minecraft) PC 版第三方启动器。纯 Python、**零第三方依赖**（核心启动器仅用标准库），界面用内嵌 WebView 渲染，界面清爽，下载飞快。

> ⚠️ 本启动器与 Mojang / Microsoft 无关，下载的是官方版本文件。所有游戏操作请遵守 Mojang 服务条款与当地法律。

---

## ✨ 功能特性

- **版本管理** —— 从 Mojang 版本清单挑版本下载，实时进度，断点续传。
- **9 套主题** —— 深色 / 浅色 / 午夜蓝 / 森林 / 暖阳 / 樱花 / 深海 / 紫晶 / 沙丘，新图标。

- **陶瓦联机**（Terracotta 已打包进 exe） —— 与 FCL / PCL CE / HMCL 邀请码互通（Terracotta），支持开房/加入/成员列表。
- **镜像站** —— 启动器内置 http://IP:8723/ 网站，可搜索/下载版本与 Java。
- **内置镜像** —— 启动器自带局域网镜像（8723），手机同 WiFi 自动发现；版本清单/JSON、Java 8/17/21 已内置。

- **高速下载** —— 默认走 BMCLAPI 国内镜像，失败自动回退官方源；批量并发（库 48 线程 / 资源 96 线程）＋ 8 MB 以上文件 2~6 段并发 ＋ SHA1 校验 ＋ `.part` 断点续传。
- **补齐启动** —— 版本装了一半不用整版重装，一键「补齐并启动」，补完自动校验再进游戏。
- **整合包** —— 从 Modrinth 搜索、一键安装，`modrinth.index.json` 按清单并发下载（32 线程）每个模组并 SHA1 校验，路径穿越防漏洞。
- **转换器归档** —— Java⇄基岩转换结果自动保存到 `data/converted/<模组名>/`，一个模组一个文件夹，界面可直接打开文件夹。
- **自定义整合包** —— 从已安装版本挑 mods、config、resourcepacks、shaderpacks、saves、options.txt，生成 PCL 风格 ZIP（.minecraft 目录结构），也可以生成标准 `.mrpack`；支持导入 ZIP / mrpack。
- **模组管理** —— 扫描、启用/禁用、删除本地模组；站内搜索下载（Modrinth）。下载完成后自动放进当前选中版本的 `mods`，自动切到该版本并刷新本地列表；按目标游戏版本筛选，避免装错版本。
- **依赖自动补齐** —— 安装模组时自动读取 Modrinth 的 required 依赖，缺 Fabric API / Placeholder API 等前置时一起装上，已装过的依赖自动跳过。
- **模组一键更新** —— 记录从启动器安装的模组版本，检查 Modrinth 最新兼容版本，有更新可「全部更新」自动替换旧 jar。
- **模组体检** —— 检查重复模组、坏 jar、已禁用模组，发现异常直接在列表顶部提示。
- **启动器 / 游戏文件分离** —— `MCLite启动器` 放 exe、配置、账号和备份；`MCLite游戏文件` 放版本、模组、存档、资源。升级启动器不会碰游戏文件，游戏目录也可单独搬硬盘。
- **基岩版** —— 附加包下载/导入、基岩版游戏本体下载、Java ↔ 基岩版地图转换器。
- **跨网络联机** —— 公网 IPv6 / IPv4 地址清单、UPnP 路由器端口映射、连通性测试、局域网扫描。
- **Java / 基岩互通** —— 自动下载服务端与 Geyser 组件开互通房间。
- **账号系统** —— 微软正版登录（Device Code Flow）、离线账号、Yggdrasil 外置登录（LittleSkin 等），支持自定义皮肤。
- **世界时光机** —— 每次启动前自动给存档留快照，按指纹去重；回滚前再留 safety 快照，世界改坏了一键回到上一份。
- **启动次数提示** —— 每累计启动 10 次，弹一次「支持正版 / 赞助 MCLite」提示，不打断游戏，点「以后再说」就关。
- **环境配方** —— 把当前版本、加载器和模组列表导出成 `.json`，朋友导入后按 Modrinth ID 自动下载复刻。
- **模组市场 2.0** —— 搜索结果分页加载，不再只显示前 20 个；支持按下载量/关注/最新排序。
- **崩溃急救** —— 读 latest.log / crash-report，识别内存不足、Java 版本、重复模组、Fabric API 缺失、Mixin、坏 jar、GLFW 等问题，直接给“调内存 / 禁用模组 / 回滚存档 / 打开下载页”的修复按钮。
- **启动自检** —— 打开就查 Java 与版本文件（client jar / 依赖库 / 资源索引），缺了或损坏自动重新下载；贴图音效在后台补，不挡启动；可在设置里关掉。
- **主题** —— 九套配色（深色 / 浅色 / 午夜蓝 / 森林 / 暖阳 / 樱花 / 深海 / 紫晶 / 沙丘），配置持久化。

## 🖥️ 界面截图

| 启动器首页 | 整合包搜索 | 已安装整合包 |
|:---:|:---:|:---:|
| ![](预览图/0-启动器首页.png) | ![](预览图/1-整合包搜索.png) | ![](预览图/2-已安装整合包.png) |

| 浅色主题 | 跨网络联机 |
|:---:|:---:|
| ![](预览图/3-浅色主题.png) | ![](预览图/4-跨网络联机.png) |

## 📁 项目结构

```
启动器/
├── launcher.py      # 主程序：HTTP 服务 + 全部 API 路由（零第三方依赖）
├── desktop.py       # 桌面入口：原生 WebView 窗口（打包成 exe 用）
├── core/            # 核心业务模块
│   ├── auth.py      #   账号系统（微软正版 / 离线 / Yggdrasil）
│   ├── mojang.py    #   版本清单、安装、启动
│   ├── java.py      #   Java 运行时探测与自动下载
│   ├── mods.py      #   模组管理（Modrinth）
│   ├── modpack.py   #   整合包安装
│   ├── bedrock*.py  #   基岩版相关
│   ├── convert.py   #   Java ↔ 基岩 转换器
│   ├── wan.py       #   跨网络联机 / UPnP
│   ├── lan.py       #   局域网扫描
│   ├── crossplay.py #   Java/基岩互通
│   ├── tasks.py     #   后台任务管理
│   ├── net.py       #   网络工具（下载/校验/并发）
│   ├── yggdrasil.py #   Yggdrasil 外置登录
│   └── config.py    #   配置与路径管理
├── web/             # 前端（原生 HTML/CSS/JS，WebView 渲染）
├── 预览图/           # 界面截图
├── MCLite.spec      # PyInstaller 打包配置
├── 使用说明.txt      # 用户使用说明
└── 启动/打包 .bat    # 一键脚本
```

## 🚀 快速开始

**要求**：Python 3.10+（核心启动器零第三方依赖，无需 `pip install`）。

### 方式一：浏览器模式（开发 / 无需打包）

```bash
python launcher.py
```

会自动打开浏览器访问 `http://127.0.0.1:8722/`。加 `--no-browser` 可只启动服务不弹浏览器。

### 方式二：桌面模式（原生窗口）

```bash
pip install pywebview
python desktop.py
```

### 打包成单文件 exe

```bash
pip install pyinstaller pywebview
打包成exe.bat        # 或手动：python -m PyInstaller --onefile --windowed --add-data "web;web" desktop.py
```

产物在 `dist\MCLite.exe`，可任意移动，数据目录跟随 exe 走。

## ⚙️ 配置说明

所有配置保存在 `data/config.json`，首次运行自动生成。关键项：

| 配置 | 说明 |
|:---|:---|
| `game_dir` | 游戏根目录（留空使用自带的 `data/game`） |
| `client_id` | 微软登录用的 Azure 应用 ID（需自行注册并申请白名单） |
| `memory` | 默认分配内存（MB） |
| `mirror` | 下载源：`bmclapi`（默认，国内镜像）/ 官方 |
| `auto_java` | 缺匹配 Java 时自动下载官方运行时 |

> **关于微软正版登录**：由于 Mojang 要求应用 ID 白名单，本项目**不内置** Client ID。如需使用微软正版登录，请在 [aka.ms/mce-reviewappid](https://aka.ms/mce-reviewappid) 提交申请，并在「设置 → 微软应用 Client ID」填入自己的应用 ID。离线账号与 Yggdrasil 外置登录开箱即用。

## 🤝 贡献

欢迎提 issue 与 Pull Request，详见 [CONTRIBUTING.md](CONTRIBUTING.md)。

## 📄 许可证

[MIT](LICENSE) © 2026 MCLite Contributors

---

## 赞助 MCLite

如果 MCLite 帮到了你，欢迎赞助支持持续维护。

- 爱发电：https://afdian.com/a/hang0313
- 邮箱：**3102327602@qq.com**
- 邮件标题建议：MCLite 赞助 
- 赞助、定制、服务器支持都可以邮件联系。

---

## 目录结构

- `core/`、`web/`、`launcher.py`、`desktop.py`：PC 版
- `mobile/`：Android 稳定版源码（不含内置 JRE，运行打包脚本前按说明放入 `android/assets/java`）
- `pojav/`：Android 内置 Pojav 渲染器版本源码（GPLv3，见 `pojav/LICENSE`）

## 赞助 MCLite

爱发电：https://afdian.com/a/hang0313
邮箱：**3102327602@qq.com**（标题备注 `MCLite 赞助`；赞助/定制/服务器支持）


## 发布约定

- 每次交付都打 zip，放在 `D:\QQ分享\`；电脑版、手机版分开打。
- 只保留最新版本；更新后删除上一个版本的发布包、旧 APK、旧 GitHub Release 和旧 tag。
- 手机版合并为一个 APK：稳定版全部功能 + Pojav 渲染/按键。
- 视频素材只保留当前版本成片和常驻科普视频。

## 1.5.0

- 开发工作台：Fabric 模组、资源包、光影包、整合包项目
- 服务器模组同步：导出同步包，客户端自动同步
- 致谢：Decision

## 1.5.0.1

- 重画界面：新蓝黑配色、侧栏、首页启动卡片、卡片/按钮/输入框。
- 修复 820 高度窗口下侧栏底部页面被挤掉、切换后页面被 hide 的问题。

## 1.5.0.2

- 意见反馈页：填写内容后打开系统邮件客户端，收件人 3102327602@qq.com；支持复制内容。

## 1.5.0.3

- 新增星夜主题：蓝色星空旋涡背景、半透明玻璃面板、金色月亮与高亮。
- 旧默认深色自动迁移到星夜，其它主题保留。
