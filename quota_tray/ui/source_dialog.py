"""Manage detected clients and user-defined quota sources."""
from uuid import uuid4
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import shutil
import subprocess

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QComboBox, QDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QMessageBox, QPushButton, QVBoxLayout, QWidget,
)
import pywintypes

from quota_tray.providers.sources import KINDS, PRODUCTS, SourceWorker, credential


class SourceDialog(QDialog):
    def __init__(self, controller):
        super().__init__(controller.flyout, Qt.Dialog | Qt.WindowStaysOnTopHint)
        self.controller = controller
        self.cfg = controller.cfg
        self.setWindowTitle("额度中心 · 管理监控项")
        self.setMinimumWidth(476)
        self.job = None
        self.editing = None
        self.pending = None
        self.setWindowFlag(Qt.WindowContextHelpButtonHint, False)
        panel = controller.flyout
        base = "#f7f9fc" if panel.light else "#151d29"
        field = "#ffffff" if panel.light else "#202b3b"
        self.setStyleSheet(f"""
            QDialog {{background:{base}}}
            QWidget {{color:{panel.ink}; font:13px "Microsoft YaHei UI"}}
            QListWidget,QLineEdit,QComboBox,QPushButton {{
                background:{field}; border:1px solid {panel.line}; border-radius:5px; padding:6px;
            }}
            QListWidget::item {{padding:5px}}
            QListWidget::item:selected, QPushButton#primary {{background:#196bd0; color:white}}
            QPushButton:hover {{border:1px solid {panel.accent}}}
            QPushButton:disabled {{color:{panel.muted}}}
            QLabel#hint {{color:{panel.muted};font-size:12px}}
        """)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(10)
        layout.addWidget(QLabel("监控项  ·  勾选后显示在面板"))
        self.items = QListWidget()
        self.items.setFixedHeight(139)
        layout.addWidget(self.items)
        actions = QHBoxLayout()
        for text, method in (("添加", self.new), ("编辑", self.edit), ("移除", self.remove),
                             ("重新识别", self.rescan)):
            button = QPushButton(text)
            button.clicked.connect(method)
            actions.addWidget(button)
        layout.addLayout(actions)
        self.claude_button = QPushButton("Claude Code 原生订阅 · 接入或解除状态栏")
        self.claude_button.clicked.connect(self.claude_status)
        layout.addWidget(self.claude_button)
        slots = QHBoxLayout()
        slots.addWidget(QLabel("任务栏"))
        self.slots = [QComboBox(), QComboBox()]
        for box in self.slots:
            box.setMinimumWidth(150)
            box.currentIndexChanged.connect(self.save_slots)
            slots.addWidget(box, 1)
        layout.addLayout(slots)
        self.editor = QWidget()
        form = QFormLayout(self.editor)
        form.setContentsMargins(0, 5, 0, 0)
        self.kind = QComboBox()
        for kind, name in KINDS.items():
            self.kind.addItem(name, kind)
        form.addRow("服务类型", self.kind)
        self.fields = {}
        for key, title, hint in [
            ("name", "显示名称", "可给不同账号取名"),
            ("url", "HTTPS GET", "https://example.com/usage"),
            ("key", "API Key", "Bearer 密钥 · 保存在 Windows 凭据管理器"),
            ("field", "余额字段", "data.balance"),
            ("currency", "币种", "CNY 或 USD"),
            ("short", "5 小时字段", "data.five_hour.percent"),
            ("week", "每周字段", "data.weekly.percent"),
            ("short_reset", "5 小时重置", "可选 · data.five_hour.reset_at"),
            ("week_reset", "每周重置", "可选 · data.weekly.reset_at"),
        ]:
            box = QLineEdit()
            box.setPlaceholderText(hint)
            self.fields[key] = box
            form.addRow(title, box)
        self.fields["name"].setMaxLength(24)
        self.fields["key"].setEchoMode(QLineEdit.Password)
        self.login = QPushButton("打开火山方舟登录窗口")
        self.login.clicked.connect(self.open_login)
        form.addRow(self.login)
        self.kind.currentIndexChanged.connect(self.change_kind)
        layout.addWidget(self.editor)
        self.message = QLabel()
        self.message.setObjectName("hint")
        self.message.setWordWrap(True)
        layout.addWidget(self.message)
        bottom = QHBoxLayout()
        self.test = QPushButton("测试连接")
        self.save = QPushButton("保存监控项")
        self.save.setObjectName("primary")
        close = QPushButton("完成")
        self.test.clicked.connect(lambda: self.submit(False))
        self.save.clicked.connect(lambda: self.submit(True))
        close.clicked.connect(self.accept)
        for button in (self.test, self.save, close):
            button.setAutoDefault(False)
            bottom.addWidget(button)
        layout.addLayout(bottom)
        self.items.itemChanged.connect(self.toggle_source)
        self.items.itemDoubleClicked.connect(self.edit)
        self.items.setToolTip("双击手动监控项可编辑，取消勾选可隐藏")
        self.reload()
        self.new()

    def claude_status(self):
        folder = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
        path = folder / "settings.json"
        try:
            raw = path.read_bytes() if path.exists() else b"{}"
            config = json.loads(raw)
            current = config.get("statusLine") or {}
            previous = current.get("command", "")
            python = Path(sys.executable).with_name("python.exe").as_posix()
            adapter = (Path(__file__).resolve().parents[2] / "windows" / "claude_status.py").as_posix()
            command = f'"{python}" "{adapter}"'
            if getattr(sys, "frozen", False):
                command = '"' + Path(sys.executable).with_name("ClaudeStatus.exe").as_posix() + '"'
            prefix = command + " --forward | "
            if previous == command or previous.startswith(prefix):
                action = "解除"
                if previous == command:
                    config.pop("statusLine")
                else:
                    current["command"] = previous[len(prefix):]
            else:
                action = "接入"
                if current and current.get("type") != "command":
                    self.message.setText("当前状态栏使用非命令配置，无法自动接入。")
                    return
                config["statusLine"] = dict(current, type="command",
                                            command=prefix + previous if previous else command)
            if QMessageBox.question(self, action + " Claude Code",
                    f"确认{action} Claude Code 原生额度？将更新用户 settings.json 的 statusLine 命令，"
                    "保留已有命令。接入后仅在本地保存两项用量百分比和重置时间。") != QMessageBox.Yes:
                return
            if (path.read_bytes() if path.exists() else b"{}") != raw:
                self.message.setText("设置文件已变化，请重试。")
                return
            folder.mkdir(exist_ok=True, parents=True)
            with tempfile.NamedTemporaryFile(dir=folder, delete=False, mode="w", encoding="utf8") as stream:
                json.dump(config, stream, indent=2, ensure_ascii=False)
            Path(stream.name).replace(path)
            if action == "解除":
                (folder / "quota-tray-limits.json").unlink(missing_ok=True)
            self.message.setText("已" + action + "，请在 Claude Code 新会话中查看。")
        except (OSError, ValueError, TypeError, AttributeError):
            self.message.setText("无法更新 Claude Code 状态栏，请检查设置文件。")

    def reload(self):
        self.claude_button.setVisible("claude" in self.controller.detected)
        self.items.blockSignals(True)
        self.items.clear()
        sources = self.controller.source_names()
        for uid, name in sources.items():
            reading = self.controller.readings.get(uid)
            origin = self.controller.source_category(uid)
            status = (reading.error or reading.cache_label) if reading else ""
            item = QListWidgetItem(f"{origin}    {name}    {status}")
            item.setData(Qt.UserRole, uid)
            item.setCheckState(Qt.Unchecked if uid in self.cfg.get("hidden", []) else Qt.Checked)
            self.items.addItem(item)
        self.items.blockSignals(False)
        for box, uid in zip(self.slots, self.controller.slot_ids()):
            box.blockSignals(True)
            box.clear()
            box.addItem("不显示", "")
            for key, name in sources.items():
                if key not in self.cfg.get("hidden", []):
                    box.addItem(name, key)
            box.setCurrentIndex(max(0, box.findData(uid)))
            box.blockSignals(False)

    def toggle_source(self, item):
        hidden = set(self.cfg.get("hidden", []))
        uid = item.data(Qt.UserRole)
        if item.checkState() == Qt.Checked:
            hidden.discard(uid)
        else:
            hidden.add(uid)
        previous = self.cfg.get("hidden", [])
        self.cfg["hidden"] = sorted(hidden)
        if not self.controller.apply_sources():
            self.cfg["hidden"] = previous
        self.reload()

    def save_slots(self):
        previous = self.controller.slot_ids()
        self.cfg["slots"] = [box.currentData() or "" for box in self.slots]
        if not self.controller.apply_sources():
            self.cfg["slots"] = previous
            self.reload()

    def rescan(self):
        self.controller.scan_sources()
        self.reload()
        self.message.setText("正在识别本地订阅并刷新额度…")

    def open_login(self):
        exe = shutil.which("arkcli.exe") or shutil.which("arkcli.cmd")
        if not exe:
            self.message.setText("未检测到 arkcli，请先安装火山方舟 CLI。")
            return
        try:
            subprocess.Popen([exe, "auth", "login", "volc-sso"],
                             creationflags=subprocess.CREATE_NEW_CONSOLE)
            self.message.setText("完成浏览器登录后，点「测试连接」。")
        except OSError:
            self.message.setText("无法启动登录窗口，请检查 arkcli。")

    def new(self):
        if self.job:
            return
        self.editing = None
        self.kind.setEnabled(True)
        self.kind.setCurrentIndex(0)
        for box in self.fields.values():
            box.clear()
        self.fields["currency"].setText("CNY")
        self.change_kind()

    def change_kind(self):
        kind = self.kind.currentData()
        visible = {"name"}
        if kind not in PRODUCTS:
            visible.add("key")
        if kind in ("money", "remaining", "used"):
            visible.add("url")
        if kind == "money":
            visible.update(("field", "currency"))
        if kind in ("remaining", "used"):
            visible.update(("short", "week", "short_reset", "week_reset"))
        for key, box in self.fields.items():
            box.setVisible(key in visible)
            self.editor.layout().labelForField(box).setVisible(key in visible)
        self.login.setVisible(kind in PRODUCTS)
        self.fields["name"].setText("DeepSeek" if kind == "deepseek" else PRODUCTS.get(kind, ""))
        self.fields["key"].clear()
        self.fields["key"].setPlaceholderText("保留原密钥请留空" if self.editing else "Bearer 密钥 · 存入 Windows 凭据管理器")
        if kind in PRODUCTS:
            self.message.setText("使用当前 arkcli 登录的账号，按套餐读取 5 小时和每周额度。")
        elif kind == "deepseek":
            self.message.setText("填入 DeepSeek API Key 可查询总余额及赠送余额。")
        else:
            self.message.setText("填写 JSON 字段路径，数组用数字索引。百分比范围 0–100，时间支持 ISO 或 Unix 时间戳。")
        self.layout().activate()
        self.adjustSize()
        if self.isVisible():
            area = self.screen().availableGeometry()
            self.move(self.x(), max(area.top() + 34, min(self.y(), area.bottom() - self.height() - 8)))

    def selected(self):
        item = self.items.currentItem()
        uid = item.data(Qt.UserRole) if item else None
        spec = next((x for x in self.cfg.get("sources", []) if x["id"] == uid), None)
        if not spec:
            self.message.setText("请选择手动监控项。自动识别项可取消勾选以隐藏。")
        return spec

    def edit(self):
        if self.job:
            return
        spec = self.selected()
        if not spec:
            return
        self.new()
        self.editing = spec
        self.kind.setCurrentIndex(self.kind.findData(spec["kind"]))
        self.kind.setEnabled(False)
        self.change_kind()
        for key, value in spec.items():
            if key in self.fields and key != "key":
                self.fields[key].setText(value)

    def remove(self):
        if self.job:
            return
        spec = self.selected()
        if not spec or QMessageBox.question(self, "移除监控项", "移除该监控项及其已保存的密钥？") != QMessageBox.Yes:
            return
        uid = spec["id"]
        index = self.cfg["sources"].index(spec)
        hidden = self.cfg.get("hidden", [])
        self.cfg["sources"].remove(spec)
        self.cfg["hidden"] = [x for x in self.cfg.get("hidden", []) if x != uid]
        if not self.controller.apply_sources():
            self.cfg["sources"].insert(index, spec)
            self.cfg["hidden"] = hidden
            self.controller.render_rows()
            self.message.setText("移除失败 · 请检查目录写入权限")
            return
        self.controller.readings.pop(uid, None)
        self.reload()
        self.new()
        try:
            credential(uid, "")
        except pywintypes.error:
            self.message.setText("监控项已移除，Windows 凭据清理失败。")

    def submit(self, save):
        if self.job:
            return
        spec = {k: box.text().strip() for k, box in self.fields.items()
                if not box.isHidden() and k != "key"}
        spec["kind"] = kind = self.kind.currentData()
        spec["id"] = self.editing["id"] if self.editing else uuid4().hex
        key = self.fields["key"].text().strip()
        if not spec["name"] or (kind in ("remaining", "used") and not (spec["short"] or spec["week"])):
            self.message.setText("请填写名称和至少一个适用的额度字段。")
            return
        if self.editing and not key and spec.get("url") != self.editing.get("url"):
            self.message.setText("地址发生变化，请重新输入密钥或新建无密钥项目。")
            return
        self.pending = spec, save
        self.editor.setEnabled(False)
        self.test.setEnabled(False)
        self.save.setEnabled(False)
        self.message.setText("正在读取额度…")
        self.job = SourceWorker(spec["id"], spec, key or None)
        self.job.ready.connect(self.finish_test)
        self.job.start()

    def finish_test(self, uid, result):
        self.job.wait()
        self.job.deleteLater()
        self.job = None
        self.editor.setEnabled(True)
        self.test.setEnabled(True)
        self.save.setEnabled(True)
        spec, save = self.pending
        if result.error and not (save and spec["kind"] in PRODUCTS):
            self.message.setText(result.error + "，未保存。")
            return
        if not save:
            values = [f"{w.label} {w.remaining_percent:.1f}%" for w in (result.short, result.week) if w]
            self.message.setText("连接成功 · " + (result.balance or " · ".join(values)))
            return
        key = self.fields["key"].text().strip()
        old_key = None
        try:
            if key and spec["kind"] not in PRODUCTS:
                old_key = credential(uid)
                credential(uid, key)
        except (pywintypes.error, ValueError):
            self.message.setText("密钥无法存入 Windows 凭据管理器，请检查长度和权限。")
            return
        original = self.editing.copy() if self.editing else None
        previous = self.controller.readings.get(uid)
        checked = self.controller.checked.get(uid)
        if self.editing:
            self.editing.update(spec)
        else:
            self.cfg.setdefault("sources", []).append(spec)
        self.controller.readings[uid] = result
        self.controller.checked[uid] = time.monotonic()
        if not self.controller.apply_sources():
            if original is None:
                self.cfg["sources"].remove(spec)
            else:
                self.editing.clear()
                self.editing.update(original)
            for data, value in ((self.controller.readings, previous), (self.controller.checked, checked)):
                if value is None:
                    data.pop(uid, None)
                else:
                    data[uid] = value
            self.message.setText("未保存 · 请检查目录写入权限后重试")
            if old_key is not None:
                try:
                    credential(uid, old_key)
                except (pywintypes.error, ValueError):
                    self.message.setText("配置未保存，原密钥恢复失败，请重新设置")
            return
        self.reload()
        self.new()
        self.message.setText("已保存 · " + (result.error or spec["name"]))

    def done(self, code):
        if self.job:
            self.message.setText("正在查询，请等待读取完成。")
            return
        super().done(code)
