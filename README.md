<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/dark.png">
  <img src="docs/images/light.png" width="100%" alt="AI 额度中心 · 在 Windows 任务栏查看 Codex 和 Antigravity 的剩余百分比，展开面板查看重置时间与 DeepSeek 余额">
</picture>

<p align="center">
  <a href="https://github.com/liudongkun/agent-quota-tray/releases/download/v1.3.1/AIQuota-v1.3.1-Windows-x64.zip"><img src="docs/images/download.svg" width="320" alt="下载 Windows x64 免安装版 ZIP"></a><br>
  <a href="https://github.com/liudongkun/agent-quota-tray/releases/tag/v1.3.1">v1.3.1 · 发行说明与校验值</a>　·　无需安装 Python
</p>

<p align="center">
  <a href="#快速开始"><b>快速开始</b></a>　·　
  <a href="docs/guide.md">图文指南</a>　·　
  <a href="docs/guide.md#自定义接口">接入自己的服务</a>　·　
  <a href="docs/guide.md#常见问题">常见问题</a>　·　
  <a href="docs/development.md">源码运行</a>
</p>

**AI 额度中心** 把常用 AI 工具的订阅额度和 API 余额放进 Windows 任务栏。写代码时，抬眼就能看见哪项额度还充足。想知道下一次重置时间，点一下额度条就行。

| 任务栏常驻 | 单击展开 | 自由摆放 |
| :--- | :--- | :--- |
| 选两项常用服务，分别显示在上、下两行。 | 分开看订阅百分比和 API 金额，底部显示今日与累计 Codex 用量。 | 额度条、托盘图标和桌面悬浮随时切换。支持边缘吸附和跟随系统主题。 |

## v1.3.1 · 刷新与缓存

查询暂时失败时，面板会保留上次读数，标出「缓存」和读取时间。鼠标悬停可查看失败原因。后台忙时点击刷新，当前查询结束后会再查一次。

本机用量约每分钟自动更新，隐藏 Codex 后会停止扫描其记录。估价页会记住每个模型的单价。[查看本次更新](https://github.com/liudongkun/agent-quota-tray/releases/tag/v1.3.1)

## 关闭桌面客户端也能查额度

Codex 和 Antigravity 现在通过各自的命令行工具（CLI）查询 5 小时和每周剩余额度。首次使用请安装并登录对应的 CLI。额度中心约每分钟刷新一次，点击面板顶部的刷新按钮可立即查询。

| 服务 | 在 PowerShell 中检查 | 正常结果 |
| --- | --- | --- |
| Codex | `codex login status` | 已使用 ChatGPT 登录 |
| Antigravity | `agy --no-server usage --json` | 返回 Gemini 模型组额度 |

便携包不含这两个 CLI。升级前请先检查命令是否可用。历史用量统计仍来自本机记录。

## 查看多服务用量

<p align="center">
  <img src="docs/images/usage.png" width="47%" alt="Codex 近 30 天用量趋势">
  <img src="docs/images/heatmap.png" width="47%" alt="深色模式下的 Codex 热力图">
</p>

点刷新，自动识别本机支持的订阅。点折线图，在原面板切换 ChatGPT、Gemini 和 DeepSeek，查看趋势、热力图和排行。ChatGPT 只统计本机 Codex 会话，Gemini 和 DeepSeek 依赖本机可读取的用量记录。图片均为模拟数据。

[了解统计口径与额度预测](docs/guide.md#用量统计)

## 快速开始

**[下载 Windows x64 便携包](https://github.com/liudongkun/agent-quota-tray/releases/download/v1.3.1/AIQuota-v1.3.1-Windows-x64.zip)**

1. 将 `AIQuota-v1.3.1-Windows-x64.zip` **全部解压**到可写文件夹，保留 `_internal` 目录。
2. 双击 **`AIQuota.exe`**。无需安装 Python。点击任务栏额度条或通知区图标，打开面板。
3. 点刷新识别本地订阅。点右上角 **＋**，添加 API 或调整服务，再用「任务栏」旁的两个下拉框安排显示顺序。

**从 GitHub 下载了源码**　绿色 Code 菜单里的 ZIP 是源码包。按[源码运行指南](docs/development.md)安装依赖并启动。

> 任务栏嵌入主要适配 Windows 10 主屏横向任务栏。Windows 11 尚未实机验证。遇到停靠问题，可右键托盘图标选择「桌面悬浮」。

## 支持哪些服务

| 服务 | 能看到什么 | 如何接入 |
| :--- | :--- | :--- |
| **Codex** | 5 小时和每周剩余量、重置时间、今日用量 | 登录 Codex CLI，历史用量读取本机会话记录 |
| **Antigravity** | Gemini 模型组的周期额度 | 登录支持 `agy usage --json` 的 AGY CLI |
| **Claude Code** | 原生订阅的周期额度 | 在管理窗口确认接入状态栏 |
| **DeepSeek** | API 总余额和赠送余额 | 添加自己的 API Key |
| **火山方舟** | Coding Plan、Agent Plan 的周期额度 | 登录 `arkcli`，选择对应套餐 |
| **自定义服务** | 账户金额、已用或剩余百分比 | [配置 HTTPS 接口和 JSON 字段](docs/guide.md#自定义接口) |

## 怎样读懂额度

<p align="center"><img src="docs/images/pending.png" width="358" alt="5 小时额度待使用，每周仍剩 28%"></p>

**待使用** 表示上个周期已结束，正在等新记录。浅绿色虚线对应任务栏的「待用」。CLI 返回新周期后会自动更新，无需反复刷新。灰色横线表示暂无数据。两个周期独立更新。

<p align="center"><img src="docs/images/panel.png" width="358" alt="示例面板显示 Codex 短期剩余 72%、每周剩余 88%，DeepSeek 总余额 36.80 元"></p>

- **72% 和 88%** 分别对应 Codex 的 5 小时和每周窗口。两个窗口独立重置，下方时间按电脑本地时区显示。
- **¥36.80** 是 DeepSeek 总余额，已包含 ¥5.00 赠送金。
- **今日与累计** 只统计本机 Codex，Token 数包含缓存用量。图中数字均为演示数据。

## 数据与隐私

窗口位置、监控项和自定义接口地址保存在本机 `config.json`。手动添加的密钥由 Windows 凭据管理器保管。查询 API 余额会向相应服务商发送请求，添加自定义接口前请核对域名。

[查看数据来源、刷新频率与清理步骤 →](docs/guide.md#数据与清理)
