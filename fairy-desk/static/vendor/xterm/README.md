# xterm.js (vendored)

本地内置的终端前端库，供中屏控制台的「终端」标签使用。

| 文件 | 来源 | 版本 |
|------|------|------|
| `xterm.js`     | npm `@xterm/xterm`     | 5.5.0 |
| `xterm.css`    | npm `@xterm/xterm`     | 5.5.0 |
| `addon-fit.js` | npm `@xterm/addon-fit` | 0.10.0 |

许可证见 `LICENSE`（MIT，Copyright (c) 2017-2022 The xterm.js authors）。

## 为什么内置而不用 CDN

FAIRY-DESK 是本地运行的监控面板，内置可保证断网环境下终端照常可用，
也避免 CDN 不可达时整个终端标签失效。

## 如何升级

```bash
npm pack @xterm/xterm@<版本> @xterm/addon-fit@<版本>
# 解包后复制 lib/xterm.js、css/xterm.css、lib/addon-fit.js 到本目录
```
