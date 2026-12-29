[← AI 额度中心](../README.md)　/　开发文档

# 从源码运行

在 Windows 10 上使用 Python 3.12。在项目根目录打开 PowerShell，执行以下命令。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe app.py --test
.\.venv\Scripts\pythonw.exe app.py
```

自检会读取本地历史记录，并在已安装 Codex CLI 时尝试联网查询额度。自检通过只代表面板和历史记录读取正常。首次启动会自动识别本机客户端。重复启动可展开或收起面板。Windows 10 主屏横向任务栏支持嵌入显示，其他布局可能回退到通知区。

## 可选的 Windows 启动器

`windows/start.bat`、`windows/start_silent.vbs` 和 C# 启动器使用 `C:\ProgramData\anaconda3` 下的 Python。使用上述虚拟环境时，直接运行虚拟环境中的 Python 即可。

在已安装该 Anaconda 环境和项目依赖的电脑上，可通过 PowerShell 编译带图标的任务栏启动器。

```powershell
& "$env:WINDIR\Microsoft.NET\Framework64\v4.0.30319\csc.exe" /nologo /target:winexe /win32icon:assets\quota.ico /out:CodexQuota.exe /reference:System.Windows.Forms.dll windows\QuotaLauncher.cs
```

右键生成的 `CodexQuota.exe` 可将它固定到任务栏。

## 目录结构

| 路径 | 职责 |
| --- | --- |
| `app.py` | 固定入口，供快捷方式和开机启动使用 |
| `quota_tray/app.py` | 应用生命周期、托盘与刷新调度 |
| `quota_tray/providers/` | CLI 调用、订阅识别与余额读取 |
| `quota_tray/stats/` | 本机历史用量、聚合与预测 |
| `quota_tray/ui/` | 额度条、图标、用量页、管理窗口与任务栏停靠 |
| `windows/` | Windows 便携版构建、启动器和 Claude 状态栏适配器 |
| `assets/` | 应用图标、服务标识与许可 |
| `docs/` | 使用指南与开发文档 |

源码版升级时，原先由 Claude Code 引用根目录 `claude_status.py` 的用户需先在旧版解除接入，再用新版重新接入。便携版的 `ClaudeStatus.exe` 路径保持不变。

## 构建 Windows x64 便携版

在项目根目录、已激活的 Python 3.12 虚拟环境中执行。构建脚本要求输出目录下没有旧的 `AIQuota` 文件夹，避免误打包个人配置。

```powershell
python -m pip install pyinstaller
.\windows\build.ps1
$check = Start-Process .\dist\AIQuota\AIQuota.exe -ArgumentList '--test' -WindowStyle Hidden -Wait -PassThru
$check.ExitCode
```

退出码应为 0。另请启动面板，确认刷新后两项额度和重置时间与 CLI 一致。发布时附上离线使用指南、图标许可和依赖许可。不要从正在使用的程序目录打包。
