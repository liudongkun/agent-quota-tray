[← AI 额度中心](../README.md)　/　开发文档

# 从源码运行

在 Windows 10 上使用 Python 3.12。在项目根目录打开 PowerShell，执行以下命令。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe app.py --test
.\.venv\Scripts\pythonw.exe app.py
```

自检读取本地 Codex 记录。首次启动会自动识别本机客户端。重复启动可展开或收起面板。Windows 10 主屏横向任务栏支持嵌入显示，其他布局可能回退到通知区。

## 可选的 Windows 启动器

`start.bat`、`start_silent.vbs` 和 C# 启动器使用 `C:\ProgramData\anaconda3` 下的 Python。使用上述虚拟环境时，直接运行虚拟环境中的 Python 即可。

在已安装该 Anaconda 环境和项目依赖的电脑上，可通过 PowerShell 编译带图标的任务栏启动器。

```powershell
& "$env:WINDIR\Microsoft.NET\Framework64\v4.0.30319\csc.exe" /nologo /target:winexe /win32icon:quota.ico /out:CodexQuota.exe /reference:System.Windows.Forms.dll QuotaLauncher.cs
```

右键生成的 `CodexQuota.exe` 可将它固定到任务栏。

## 验证与构建 Windows x64 便携版

在项目根目录、已激活的 Python 3.12 虚拟环境中执行。

```powershell
python -m unittest test_usage test_usage_page
python -m pip install pyinstaller
python -m PyInstaller --windowed --onedir --noupx --name AIQuota --icon quota.ico --add-data "assets/brands;assets/brands" --hidden-import zstandard.backend_c app.py
python -m PyInstaller --onefile --console --noupx --distpath dist/AIQuota --name ClaudeStatus --icon quota.ico claude_status.py
```

发布时一并保留图标许可和依赖许可，附上离线使用指南。请从干净的构建目录打包，避免包含运行后的配置和锁文件。
