# AI 额度中心

Windows 10 桌面额度监控工具。任务栏显示两项常用额度，点击展开订阅和 API 余额，支持浅色、深色和跟随系统主题。

## 从源码启动

在 Windows 10 上使用 Python 3.12。在项目根目录打开 PowerShell，执行以下命令。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe app.py --test
.\.venv\Scripts\pythonw.exe app.py
```

自检读取本地 Codex 记录。首次启动会自动识别本机客户端。重复启动可展开或收起面板。Windows 10 主屏横向任务栏支持嵌入显示，其他布局可能回退到通知区。

## 操作

- 任务栏显示 Codex 和 Antigravity Gemini 的 5 小时、每周剩余百分比。单击查看订阅重置时间和独立的 API 余额。仅图标模式显示第一项的 5 小时剩余值。
- 面板顶部从左到右依次为添加与管理、刷新、固定、边缘吸附、设置、收起。拖动面板空白处可移动并记住位置。开启吸附后靠近屏幕工作区边缘 18 像素以内自动对齐。桌面悬浮条拖到主屏底部任务栏可恢复停靠。
- 右键或点设置切换额度条、仅图标、桌面悬浮。外观默认跟随 Windows 系统主题和透明效果，也可手动选浅色或深色。开启融合效果后，任务栏按钮根据左右相邻底色绘制渐变，悬浮条和面板使用半透明背景。
- Codex 每 10 秒增量读取 ~/.codex/sessions 本地日志。今日统计是当天各会话的累计 token 增量，包含缓存用量。其他设备消耗要等本机收到新快照。
- Antigravity 每 60 秒读取运行中的本地桌面客户端提供的额度摘要。手动刷新可立即查询。仅展示 Gemini 模型组。关闭客户端或无记录时显示横线，重置时间按本地时区显示。

## 添加和管理

点击面板的 ＋ 或右键「添加和管理监控项」。勾选控制面板显示，两个下拉框分别指定任务栏上、下两行。超过六项时滚轮翻看。每分钟重新识别本机客户端。

- 订阅按产品展示，第二行标明账号套餐（如 ChatGPT Plus、Google AI Pro）。Antigravity 仅统计 Gemini 模型组，套餐名由本地客户端提供。Claude Code 只展示原生订阅的周期额度。API 余额单独按服务商和账号管理，通过「＋」添加。
- 原生 Claude Code 订阅首次需在管理窗口确认接入状态栏。新会话收到 rate_limits 后，claude_status.py 将数字和重置时间写入 Claude 配置目录的 quota-tray-limits.json。已有状态栏命令接收原始输入。再次点击同一按钮可解除。
- 手动添加 DeepSeek 可设置不同的账号别名。方舟套餐选个人版或团队版，复用 arkcli 登录态，过期时通过登录按钮重新授权。套餐数据为周期快照。手动项每五分钟刷新，也可立即刷新。
- 自定义接口支持 HTTPS GET、可选 Bearer 鉴权、JSON 对象或数组路径（例如 data.limits.0.percent）。填已用或剩余百分比，支持单独填写 5 小时或每周。密钥只通过 Windows 凭据管理器保存。请使用不含敏感参数的 URL，凭据填在密钥栏。

## 本地数据

窗口位置、监控项和自定义接口地址保存在项目目录下的 `config.json`。手动添加的密钥由 Windows 凭据管理器保管。换电脑后需要重新配置监控项和授权。仓库排除了本地配置、运行锁和构建产物。

## 可选的 Windows 启动器

`start.bat`、`start_silent.vbs` 和 C# 启动器使用 `C:\ProgramData\anaconda3` 下的 Python。使用上述虚拟环境时，直接运行虚拟环境中的 Python 即可。

在已安装该 Anaconda 环境和项目依赖的电脑上，可通过 PowerShell 编译带图标的任务栏启动器。

```powershell
& "$env:WINDIR\Microsoft.NET\Framework64\v4.0.30319\csc.exe" /nologo /target:winexe /win32icon:quota.ico /out:CodexQuota.exe /reference:System.Windows.Forms.dll QuotaLauncher.cs
```

右键生成的 `CodexQuota.exe` 可将它固定到任务栏。
