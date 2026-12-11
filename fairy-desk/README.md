# 🧿 FAIRY-DESK

**妖精桌面情报台** - 三联屏网页化指挥桌面 + AI Agent

一个赛博朋克风格的多屏监控仪表板，支持实时态势感知、AI 助手、新闻聚合和系统监控。

![Preview](https://img.shields.io/badge/Preview-38080-cyan?style=flat-square)
![Python](https://img.shields.io/badge/Python-3.11+-blue?style=flat-square)
![License](https://img.shields.io/badge/License-MIT-green?style=flat-square)

## ✨ 功能特性

### 🖥️ 三屏布局

| 屏幕 | 功能 | 说明 |
|------|------|------|
| **左屏** | 态势监控 | CCTV、地图、航班、船舶、网络攻击地图 |
| **中屏** | 控制台 | 系统监控、终端、Claude Code、AI Agent |
| **右屏** | 情报视窗 | 社交媒体、新闻 RSS、股票行情、告警日志 |

### 🔧 核心功能

- **🗺️ 内置地图** - Leaflet + OpenStreetMap 暗色主题
- **🚢 船舶追踪** - MarineTraffic / VesselFinder 集成
- **📱 社交媒体轮播** - X/Twitter、Threads、Bluesky、Mastodon、Reddit、微博
- **🖥️ 内置终端** - 真实 PTY 会话，可运行任意命令与 TUI 程序（vim / top / claude），无需外部依赖
- **🧿 Claude Code 终端** - 通过 claude-code-web 在浏览器中使用 Claude Code
- **📈 股票行情** - TradingView 图表小组件
- **📰 新闻聚合** - RSS 订阅（BBC、Reuters、NHK 等）
- **🚨 告警系统** - SSE 实时推送 + HIDRS 集成
- **⚙️ 可配置** - Tab 管理、主题、加载策略

## 🚀 快速开始

### 方式一：独立运行

```bash
cd fairy-desk

# 安装依赖
pip install -r requirements.txt

# 启动服务
python app.py
```

访问 http://localhost:38080

### 方式二：集成 Claude Code

```bash
cd fairy-desk

# Linux/macOS
./start-with-claude.sh

# Windows
start-with-claude.bat
```

这会同时启动：
- FAIRY-DESK @ http://localhost:38080
- claude-code-web @ http://localhost:3000

### 方式三：Docker

```bash
docker-compose up --build
```

## 📁 项目结构

```
fairy-desk/
├── app.py                 # Flask 后端主程序
├── terminal.py            # 内置终端：真实 PTY + WebSocket 桥接
├── config.json            # 配置文件
├── requirements.txt       # Python 依赖
├── start-with-claude.sh   # Linux/macOS 启动脚本
├── start-with-claude.bat  # Windows 启动脚本
├── static/
│   ├── css/
│   │   └── theme.css      # 赛博朋克主题
│   ├── js/
│   │   └── core.js        # 核心 JavaScript
│   └── vendor/
│       └── xterm/         # 内置的 xterm.js（终端前端，离线可用）
└── templates/
    ├── index.html         # 主入口
    ├── left.html          # 左屏
    ├── center.html        # 中屏
    ├── right.html         # 右屏
    ├── settings.html      # 设置页
    ├── preview.html       # 三联屏预览
    └── widgets/           # 内置小组件
        ├── map.html       # Leaflet 地图
        ├── marine.html    # 船舶追踪
        ├── social.html    # 社交媒体轮播
        └── terminal.html  # Claude Code 终端
```

## 🔗 路由说明

| 路由 | 说明 |
|------|------|
| `/` | 主入口页（选择屏幕） |
| `/left` | 左屏 - 态势监控 |
| `/center` | 中屏 - 控制台 |
| `/right` | 右屏 - 情报视窗 |
| `/preview` | 三联屏预览模式 |
| `/settings` | 设置页面 |
| `/widget/map` | 地图小组件 |
| `/widget/marine` | 船舶追踪小组件 |
| `/widget/social` | 社交媒体小组件 |
| `/widget/terminal` | Claude Code 终端 |

## ⚙️ API 端点

| 端点 | 方法 | 说明 |
|------|------|------|
| `/api/system/stats` | GET | 系统状态（CPU/内存/网络/GPU） |
| `/api/system/logs` | GET | 系统日志 SSE 流 |
| `/api/feeds/news` | GET | RSS 新闻聚合 |
| `/api/terminal/info` | GET | 终端可用性与访问令牌（仅本机、同源） |
| `/ws/terminal` | WS | 内置终端 WebSocket（真实 PTY） |
| `/api/cctv/check` | POST | 检测 CCTV 源是否可用（仅本机、同源） |
| `/api/cctv/resolve` | POST | 把 YouTube 链接转成可嵌入地址（仅本机、同源） |
| `/api/config` | GET/POST | 配置管理 |
| `/api/config/tabs` | GET/POST | Tab 管理 |
| `/api/config/tabs/<id>` | PUT/DELETE | 单个 Tab 操作 |
| `/api/events/stream` | GET | 事件/告警 SSE 流 |
| `/api/hidrs/status` | GET | HIDRS 连接状态 |
| `/api/hidrs/proxy/<path>` | GET | HIDRS API 代理 |
| `/health` | GET | 健康检查 |

## 🎨 配置说明

编辑 `config.json` 自定义：

```json
{
  "server": {
    "host": "0.0.0.0",
    "port": 38080
  },
  "hidrs": {
    "endpoint": "http://localhost:5000",
    "auto_detect": true
  },
  "left_screen": {
    "tabs": [
      {
        "id": "custom",
        "name": "自定义",
        "icon": "🌐",
        "url": "https://example.com",
        "loadStrategy": "lazy"
      }
    ]
  },
  "right_screen": {
    "news": {
      "feeds": [
        {"name": "BBC", "url": "https://...", "enabled": true}
      ]
    },
    "stocks": {
      "symbols": ["AAPL", "BTCUSD"]
    }
  },
  "theme": {
    "primary_color": "#00f0ff"
  }
}
```

### 加载策略 (loadStrategy)

| 策略 | 说明 |
|------|------|
| `background` | 后台预加载，切换时立即显示 |
| `lazy` | 首次切换时才加载 |
| `smart` | 智能判断（根据网络和内存） |

## 🔌 HIDRS 集成

FAIRY-DESK 可作为 [HIDRS](../README.md)（全息拉普拉斯互联网爬虫系统）的可视化前端。

启用 HIDRS 后可获得：
- 🔗 网络拓扑实时监控
- 📊 Fiedler 值异常检测
- 🔍 全息搜索功能
- 🤖 AI 决策反馈

```bash
# 先启动 HIDRS
cd ../backend && python crawler_server.py

# 再启动 FAIRY-DESK
cd ../fairy-desk && python app.py
```

## 🖥️ 内置终端

中屏控制台的「终端」标签是一个**真实的 PTY 会话**，由后端 `terminal.py`
通过 `/ws/terminal` 桥接到浏览器端的 xterm.js。可以直接运行任意命令，
包括 `vim`、`top`、`claude` 这类全屏 TUI 程序，窗口尺寸会自动同步。

无需安装 ttyd 或任何外部程序，执行 `pip install -r requirements.txt`
即可（Linux/macOS 装 `flask-sock`，Windows 另装 `pywinpty`）。

### 安全说明

终端等同于 shell 权限，因此默认做了四层限制：

| 限制 | 说明 |
|------|------|
| 访问令牌 | 进程启动时随机生成，不落盘，WebSocket 必须携带 |
| 来源校验 | 校验 Origin 头，阻止其它网站借用户浏览器窃取令牌并连接 |
| 仅限本机 | 默认只接受来自 `127.0.0.1` / `::1` 的连接 |
| 会话上限 | 最多 8 个并发会话 |

### 配置

```json
{
  "terminal": {
    "enabled": true,
    "shell": "",
    "cwd": "",
    "allow_remote": false,
    "allowed_origins": []
  }
}
```

| 字段 | 说明 |
|------|------|
| `enabled` | 设为 `false` 可完全关闭终端功能 |
| `shell` | 指定 shell，留空则自动选择：<br>Linux/macOS 依次尝试 `$SHELL`、`/bin/bash`、`/bin/sh`<br>Windows 依次尝试 `powershell.exe`、`pwsh.exe`、`cmd.exe` |
| `cwd` | 终端起始目录，留空则为项目根目录 |
| `allow_remote` | 允许非本机地址连接（**请确认网络环境可信**） |
| `allowed_origins` | 额外信任的来源，例如反向代理的域名 |

### 平台支持

| 平台 | 后端 | 额外依赖 |
|------|------|----------|
| Linux / macOS | 标准库 `pty` | 无 |
| Windows | ConPTY（经 `pywinpty`） | `pywinpty`，已随 requirements.txt 自动安装 |

Windows 的依赖带有 `sys_platform == "win32"` 标记，Linux/macOS 上不会被安装。

> **不要执行 `pip install ttyd`。** ttyd 是 C 语言写的程序，不是 Python 包，
> PyPI 上没有它，这条命令永远会失败。本项目的终端不再需要 ttyd。

## 📹 CCTV 源管理

左屏 CCTV 把第三方直播源嵌进 iframe。源失效时画面只是一片空白，从界面上
看不出是"还在加载"还是"这个源已经没了"。设置页提供了两个工具。

### 检测

每行的「检测」按钮，以及列表上方的「全部检测」，会让**服务端**实际请求
一次该地址，给出真实状态：

| 徽标 | 含义 |
|------|------|
| 直播中 | 正在直播，可用 |
| 可访问 | 非 YouTube 源，HTTP 请求成功 |
| 直播已结束 | 视频页还在，但没有实时画面 |
| 非直播 | 是普通视频，不是直播 |
| 禁止嵌入 | 频道禁止站外嵌入，iframe 里只会是黑屏 |
| 已失效 | 视频被删除、转为私有，或 HTTP 4xx/5xx |
| 检测失败 | 超时或网络不可达 |

必须由服务端来测：浏览器读不到跨域 iframe 的加载结果，前端区分不了
"加载中"和"加载失败"。

### 链接老失效？改用频道地址

YouTube 直播源反复失效的主要原因是：频道重开直播时 videoId 会变，原来的
`embed/<videoId>` 就指向了一场已经结束的直播。

在添加框或编辑框里粘贴**频道**链接（`/channel/UC…` 或 `/@频道名`），会自动
转成：

```
https://www.youtube.com/embed/live_stream?channel=<channelId>&autoplay=1&mute=1&controls=0
```

这种地址跟随该频道**当前正在直播的那一路**，换场次不会失效。长期监控源
建议都用这种形式。

`/@频道名` 需要联网解析成 channelId，由 `/api/cctv/resolve` 完成；
`/channel/UC…` 和 `watch?v=` 在前端本地就能转换。

### 编辑

「编辑」会把该行就地换成名称和 URL 两个输入框，Enter 保存、Esc 取消。
改动在点击页面底部「保存设置」后才写入 `config.json`。

## 🧿 Claude Code 集成

### 前置条件

1. 安装 Claude Code CLI：
   ```bash
   # macOS/Linux
   curl -fsSL https://claude.ai/install.sh | bash

   # Windows
   irm https://claude.ai/install.ps1 | iex
   ```

2. 确保 Node.js 已安装

### 使用方式

1. 启动 claude-code-web：
   ```bash
   npx claude-code-web
   ```

2. 复制终端显示的 Token

3. 在 FAIRY-DESK 中屏点击「Claude」标签

4. 填入服务地址和 Token 连接

### 功能说明

- ✅ 完整的 Claude Code CLI 功能
- ✅ 可操作本地文件系统
- ✅ 支持 git、npm 等命令
- ✅ 会话持久化

## 📱 使用场景

### 单屏预览模式

访问 `/preview` 在单屏上预览三联屏效果，适合：
- 开发调试
- 没有多显示器时预览
- 演示展示

### 真实三联屏部署

1. 访问 `/preview`
2. 点击「开启三窗口模式」
3. 将三个窗口分别拖到三台显示器
4. 各窗口按 F11 进入全屏

## 🛠️ 开发

### 添加新的左屏 Tab

1. 在 `/settings` 页面添加
2. 或直接编辑 `config.json`
3. 或调用 API：
   ```bash
   curl -X POST http://localhost:38080/api/config/tabs \
     -H "Content-Type: application/json" \
     -d '{"name":"新Tab","url":"https://...","icon":"🌐"}'
   ```

### 添加新的小组件

1. 在 `templates/widgets/` 创建 HTML 文件
2. 在 `app.py` 添加路由
3. 在配置中引用 `/widget/xxx`

## 📄 许可证

MIT License

## 🔗 相关链接

- [HIDRS 主项目](../README.md)
- [claude-code-web](https://github.com/vultuk/claude-code-web)
- [Claude Code 官方文档](https://claude.ai/code)
