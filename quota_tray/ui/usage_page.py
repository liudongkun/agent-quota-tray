"""Inline statistics inside the quota flyout. No separate top-level windows."""
from datetime import timedelta
from quota_tray.ui.brands import brand, logo, compact
from PyQt5.QtCore import QSize
from PyQt5.QtWidgets import QSizePolicy
from quota_tray.ui.quota_display import QuotaTrack, meter

from PyQt5.QtCore import Qt, QRectF, QVariantAnimation, QEasingCurve
from PyQt5.QtGui import QColor, QPainter
from PyQt5.QtWidgets import (QWidget, QLabel, QPushButton, QVBoxLayout, QHBoxLayout,
    QTableWidget, QTableWidgetItem, QHeaderView, QAbstractItemView, QDoubleSpinBox,
    QScrollArea, QFrame, QStackedWidget, QGraphicsEffect, QToolTip)

from quota_tray.providers.codex_reader import format_tokens as fmt


class Flip(QGraphicsEffect):
    """Rotate live content around its vertical axis; swap faces edge-on."""
    def __init__(self, panel):
        super().__init__(panel)
        self.panel = panel
        self.angle = 0
        self.setEnabled(False)
        self.motion = QVariantAnimation(self)
        self.motion.setDuration(310)
        self.motion.setStartValue(0.)
        self.motion.setEndValue(180.)
        self.motion.setEasingCurve(QEasingCurve.InOutSine)
        self.motion.valueChanged.connect(self.frame)
        self.motion.finished.connect(lambda: self.setEnabled(False))
        panel.setGraphicsEffect(self)

    def turn(self, target):
        if self.motion.state() == self.motion.Running or target == self.panel.on_usage:
            return
        self.target = target
        self.angle = 0
        self.setEnabled(True)
        self.motion.start()

    def frame(self, degrees):
        if degrees >= 90 and self.panel.on_usage != self.target:
            self.panel.set_face(self.target)
        self.angle = (degrees if degrees < 90 else degrees-180) * (1 if self.target else -1)
        self.update()

    def draw(self, painter):
        pixmap, offset = self.sourcePixmap(Qt.LogicalCoordinates, QGraphicsEffect.NoPad)
        center = self.panel.rect().center()
        painter.save()
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        transform = painter.worldTransform()
        transform.translate(center.x(), center.y())
        transform.scale(1, 1-.28*abs(self.angle)/90)
        transform.rotate(self.angle, Qt.YAxis)
        transform.translate(-center.x(), -center.y())
        painter.setWorldTransform(transform)
        painter.drawPixmap(offset, pixmap)
        painter.restore()


class Trend(QWidget):
    def __init__(self):
        super().__init__()
        self.setMouseTracking(True)
        self.setMinimumHeight(50)
        self.hits = []
        self.data = None

    def paintEvent(self, event):
        if self.data is None:
            return
        r, span, heat, panel = self.data
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        self.hits = []
        h = self.height()-20
        p.setPen(QColor(panel.muted))
        if not r.daily:
            p.drawText(self.rect(), Qt.AlignCenter, "暂无每日明细")
            return
        start = r.day - timedelta(days=span-1) if span else min(r.daily)
        if heat:
            start = max(start, r.day-timedelta(days=357+r.day.weekday()))
        peak = max((v for d,v in r.daily.items() if d>=start), default=1)
        days = (r.day-start).days+1
        accent = QColor("#049877" if panel.light else "#52d5af")
        if heat:
            count = (days+start.weekday()+6)//7
            dx, dy = min(13,self.width()/count), h/7
            x = (self.width()-dx*count)/2
        else:
            dx = self.width()/days
            p.fillRect(0,h,self.width(),1,QColor(panel.line))
        for i in range(days):
            day = start + timedelta(days=i)
            v = r.daily[day]
            if heat:
                col = (i+start.weekday())//7
                rect = QRectF(x+col*dx,day.weekday()*dy,dx,dy)
                color = QColor(accent if v else panel.line)
                if v:
                    color.setAlphaF(.28+.72*(v/peak)**.5)
                p.fillRect(rect.adjusted(0,0,-1,-1),color)
            else:
                rect = QRectF(i*dx,0,dx,h)
                if v:
                    width = min(32,max(1,dx*.73))
                    height = max(2,h*v/peak)
                    p.setPen(Qt.NoPen)
                    p.setBrush(accent)
                    p.drawRoundedRect(QRectF((i+.5)*dx-width/2,h-height,width,height),1.6,1.6)
            self.hits.append((rect,day,v))
        p.setPen(QColor(panel.muted))
        for align, text in [(Qt.AlignLeft,start.strftime("%m/%d")),
                            (Qt.AlignCenter,"单日峰值  "+fmt(peak)),
                            (Qt.AlignRight,r.day.strftime("%m/%d"))]:
            p.drawText(0,h+1,self.width(),19,align|Qt.AlignVCenter,text)

    def mouseMoveEvent(self, event):
        for rect,day,n in self.hits:
            if rect.contains(event.localPos()):
                QToolTip.showText(event.globalPos(), f"{day}   " + (f"{n:,} tokens" if n else "无明细"),self)
                return
        QToolTip.hideText()


def column(widget):
    layout = QVBoxLayout(widget)
    layout.setContentsMargins(0,0,0,0)
    layout.setSpacing(3)
    return layout


def tabs(layout, names, action):
    row = QHBoxLayout()
    layout.addLayout(row)
    buttons = []
    for i,name in enumerate(names):
        button = QPushButton(name)
        button.setCheckable(True)
        button.setCursor(Qt.PointingHandCursor)
        button.clicked.connect(lambda _, i=i:action(i))
        row.addWidget(button,1)
        buttons.append(button)
    return buttons


class UsagePage(QWidget):
    def __init__(self, panel):
        super().__init__(panel)
        self.panel = panel
        self.setCursor(Qt.ArrowCursor)
        self.hide()
        self.period, self.mode, self.group = 2,0,0
        self.last_uid = None
        self.preferences = {}
        self.prices = {}
        self.save_prices = None
        self.model = ""
        layout = column(self)
        self.selected = "codex"
        self.signature = None
        self.strip = QHBoxLayout()
        layout.addLayout(self.strip)
        self.ranges = tabs(layout,["今日","近 7 天","近 30 天","全部"],self.period_changed)
        self.scroll = QScrollArea()
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setWidgetResizable(True)
        self.scroll.setMinimumHeight(0)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        layout.addWidget(self.scroll,1)
        body = QWidget()
        self.scroll.setWidget(body)
        body.setAutoFillBackground(False)
        self.scroll.viewport().setAutoFillBackground(False)
        content = column(body)
        self.summary = QLabel("正在读取本机记录…",objectName="total")
        self.summary.setMinimumWidth(0)
        content.addWidget(self.summary)
        self.subtitle = QLabel(objectName="muted")
        self.summary.setTextFormat(Qt.PlainText)
        self.subtitle.setTextFormat(Qt.PlainText)
        self.subtitle.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Preferred)
        content.addWidget(self.subtitle)
        self.other = QWidget()
        extra = column(self.other)
        extra.setSpacing(8)
        self.metrics = []
        for i in range(2):
            pair = QHBoxLayout()
            title = QLabel()
            value = QLabel(objectName="muted")
            pair.addWidget(title)
            pair.addStretch()
            pair.addWidget(value)
            extra.addLayout(pair)
            bar = QuotaTrack(panel)
            extra.addWidget(bar)
            self.metrics.append((title,value,bar))
        extra.addStretch()
        self.info = QLabel(objectName="muted")
        extra.addWidget(self.info)
        content.addWidget(self.other,1)
        self.other.hide()
        self.pages = QStackedWidget()
        content.addWidget(self.pages,1)
        self.nav = tabs(layout,["趋势","热力图","排行","估价","额度"],self.choose)
        self.account = self.nav.pop()
        self.nav[1].setToolTip("按日查看，最多显示最近 52 周")
        chart = QWidget()
        self.pages.addWidget(chart)
        view = column(chart)
        self.chart = Trend()
        view.addWidget(self.chart,1)
        self.parts = QLabel()
        self.detail = QLabel(objectName="muted")
        self.speed = QLabel(objectName="accent")
        for label in (self.parts,self.detail,self.speed):
            view.addWidget(label)
        rank = QWidget()
        self.pages.addWidget(rank)
        view = column(rank)
        self.groups = tabs(view,["模型","项目","会话"],self.rank_changed)
        self.table = QTableWidget(0,3)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setShowGrid(False)
        self.table.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.table.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(25)
        self.table.horizontalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(0,QHeaderView.Stretch)
        self.table.setColumnWidth(1,104)
        self.table.setColumnWidth(2,61)
        self.table.setMinimumHeight(94)
        view.addWidget(self.table)
        price = QWidget()
        self.pages.addWidget(price)
        view = column(price)
        row = QHBoxLayout()
        view.addLayout(row)
        self.name = QLabel()
        self.name.setTextFormat(Qt.PlainText)
        self.name.setAlignment(Qt.AlignCenter)
        self.name.setFixedWidth(226)
        for step in (-1,1):
            b = QPushButton("‹" if step<0 else "›")
            b.setAccessibleName("上一个模型" if step<0 else "下一个模型")
            b.clicked.connect(lambda _,step=step:self.select_model(step))
            row.addWidget(b)
            if step<0:
                row.addWidget(self.name)
        view.addWidget(QLabel("每百万 Token 单价 · 统一币种，本机保存",objectName="muted"))
        fields = QHBoxLayout()
        view.addLayout(fields)
        self.boxes = []
        for name in ["普通输入","缓存输入","输出含推理"]:
            col = QVBoxLayout()
            fields.addLayout(col,1)
            col.addWidget(QLabel(name))
            box = QDoubleSpinBox()
            box.setRange(0,1000000)
            box.setDecimals(5)
            box.setSingleStep(.1)
            box.setButtonSymbols(box.NoButtons)
            box.setFixedWidth(94)
            box.setAccessibleName(name)
            box.valueChanged.connect(self.estimate)
            col.addWidget(box)
            self.boxes.append(box)
        self.cost = QLabel(objectName="accent")
        view.addWidget(self.cost)
        view.addWidget(QLabel("固定单价估算，不含阶梯价、写入费和折扣。",objectName="muted"))
        view.addStretch()

    def theme(self):
        p = self.panel
        fill = "#d9ecfc" if p.light else "#234668"
        sheet = f"""
            QWidget {{background: transparent; color:{p.ink}; font: 11px 'Microsoft YaHei UI';}}
            QLabel#total {{font: bold 19px 'Segoe UI';}}
            QLabel#muted {{color:{p.muted};}}
            QLabel#accent {{color:{p.accent};font-weight:bold;}}
            QPushButton {{color:{p.muted}; border:0; border-radius:5px; height:24px; font-size:12px;}}
            QPushButton:hover {{background:{p.line};}}
            QPushButton:checked {{background:{fill};color:{p.accent};font-weight:bold;}}
            QTableWidget {{border:0;selection-background-color:{fill};selection-color:{p.ink};}}
            QDoubleSpinBox {{border:1px solid {p.line};border-radius:4px;padding:3px;}}
            QScrollBar:vertical {{width:5px; background:transparent;}}
            QScrollBar::handle:vertical {{background:{p.muted};min-height:15px;border-radius:2px;}}
            QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical {{height:0;}}
        """
        self.setStyleSheet(sheet)
        self.scroll.widget().setStyleSheet(sheet)
        self.chart.update()

    def sync_services(self):
        rows = self.panel.rows
        self.services = {r.uid or brand(r) or str(i): r for i,r in enumerate(rows)}
        if not self.services:
            self.services["codex"] = None
        if self.selected not in self.services:
            self.selected = next(iter(self.services))
        signature = (self.panel.light,tuple((uid,brand(r),"ChatGPT" if brand(r)=="codex" else compact(r)) if r else (uid,"codex","ChatGPT")
                                             for uid,r in self.services.items()))
        if self.signature != signature:
            self.signature = signature
            while self.strip.count():
                self.strip.takeAt(0).widget().deleteLater()
            self.sources = {}
            for uid,key,title in signature[1]:
                b = QPushButton()
                b.setCheckable(True)
                b.setCursor(Qt.PointingHandCursor)
                b.setToolTip("ChatGPT · 仅统计本机 Codex 会话" if key=="codex" else title)
                b.setAccessibleName(title)
                b.setIcon(logo(key,self.panel.light))
                b.setIconSize(QSize(16,16))
                b.setText(b.fontMetrics().elidedText(title,Qt.ElideRight,76) if len(self.services)<=3
                          else (title[:2] if b.icon().isNull() else ""))
                b.setMinimumWidth(0)
                b.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Fixed)
                b.clicked.connect(lambda _, k=uid:self.switch(k))
                self.strip.addWidget(b,1)
                self.sources[uid] = b
        for uid,b in self.sources.items():
            b.setChecked(uid == self.selected)
        return self.services[self.selected]

    def switch(self, uid):
        self.selected = uid
        self.scroll.verticalScrollBar().setValue(0)
        self.refresh()

    def other_service(self, row):
        self.summary.setToolTip(row.name)
        self.subtitle.setText(row.cache_label or row.error or row.detail)
        self.other.setVisible(not row.error)
        if row.error:
            self.summary.setText(compact(row))
            return
        balance = bool(row.balance)
        self.summary.setText(row.balance or row.name)
        if balance:
            self.subtitle.setText(row.cache_label or row.name + "  ·  API 余额")
        details = list(row.breakdown)
        if balance and (not details or not row.note.startswith("含赠送")) and row.note:
            details.append(("其他",row.note))
        for i,(title,value,bar) in enumerate(self.metrics):
            win = (row.short,row.week)[i]
            active = (i<len(details)) if balance else True
            title.setVisible(active)
            value.setVisible(active)
            bar.setVisible(not balance)
            title.setToolTip("")
            value.setToolTip("")
            if not active:
                continue
            if balance:
                title.setText(details[i][0])
                value.setText(details[i][1])
            else:
                period = ("5 小时","每周")[i]
                view = meter(win,row.name)
                bar.set_meter(view)
                title.setText(f"{period}   {view.label}")
                active_reset = win and win.resets_at and view.state != "pending"
                value.setText(win.reset_countdown()+" 后重置" if active_reset else view.note)
                title.setToolTip(view.hint)
                value.setToolTip(view.hint)
        self.info.setText("仅提供余额，暂无 Token 明细" if balance else "仅提供周期额度，暂无 Token 明细")

    def period_changed(self, i):
        self.period = i
        self.choose(self.mode)

    def choose(self, i):
        self.mode = i
        self.preferences[self.selected] = (self.period,i)
        self.scroll.verticalScrollBar().setValue(0)
        self.refresh()

    def refresh(self):
        row = self.sync_services()
        key = brand(row) if row else "codex"
        codex = key == "codex"
        snap = self.panel.snap
        report = snap.report if codex else snap.providers.get(key)
        if self.last_uid != self.selected:
            self.period, self.mode = self.preferences.get(self.selected,(2 if codex else 3,0))
            self.last_uid = self.selected
            self.scroll.verticalScrollBar().setValue(0)
        show_stats = codex or bool(report and report.total)
        detail = not show_stats or self.mode == 4
        self.account.setVisible(not codex and show_stats)
        self.account.setChecked(detail)
        self.account.setText("余额" if key == "deepseek" else "额度")
        self.groups[1].setText("项目" if codex else "来源")
        for b in self.nav:
            b.setVisible(show_stats)
            b.setChecked(False)
        for b in self.ranges:
            b.setVisible(not detail)
        self.other.setVisible(detail)
        if detail:
            self.pages.hide()
            self.other_service(row)
            if key in ("deepseek","gemini"):
                if show_stats:
                    self.info.setText("Token 按本机服务汇总，余额按当前账户显示" if key=="deepseek"
                                      else "趋势和排行来自本机 Antigravity 会话")
                elif report is None or report.issues:
                    self.info.setText("本机用量记录暂不可读")
                else:
                    self.info.setText("尚未找到本机 Token 记录")
            return
        for buttons,selected in [(self.ranges,self.period),(self.nav,self.mode),(self.groups,self.group)]:
            for i,b in enumerate(buttons):
                b.setChecked(i==selected)
        self.pages.setVisible(bool(report))
        if not report:
            self.summary.setText(snap.error or "正在读取本机记录…")
            self.subtitle.clear()
            return
        span = (1,7,30,0)[self.period]
        r = self.current = report.select(span)
        self.pages.setCurrentIndex(max(0,self.mode-1))
        self.summary.setText(f"{r.total:,}  tokens")
        n = len(r.daily)
        avg = fmt(round(r.parts[0]/n)) if n else "—"
        self.subtitle.setText(f"{len(r.sessions)} 个会话  ·  活跃 {n} 天  ·  日均 {avg}  ·  累计 {fmt(report.total)}")
        note = {"codex":"ChatGPT · 仅本机 Codex 会话，不含网页版聊天。日均仅含有明细的活跃日。",
                "gemini":"仅统计本机 Antigravity 中可识别的 Gemini 调用，含缓存。",
                "deepseek":"本机跨账户汇总，非单个 Key。CC Switch 按请求日，Hermes 按会话开始日。"}[key]
        if r.unknown:
            note += f" {r.unknown:,} 仅有累计记录。"
        if not r.indexed:
            note += " 索引不可用，仅统计日志。"
        if r.issues:
            note += f" {r.issues} 份日志读取失败。"
        self.summary.setToolTip(note)
        if self.mode==2:
            self.rank_changed(self.group)
        elif self.mode==3:
            self.select_model(0)
        else:
            self.chart.data = r,span,self.mode==1,self.panel
            self.chart.update()
            _,inp,cached,out,reason = r.parts
            rate = f"{cached/inp:.1%}" if inp else "—"
            self.parts.setText(f"输入 {fmt(inp)}     输出 {fmt(out)}     缓存命中 {rate}")
            why = "推理未单列" if key == "deepseek" and not reason else "输出含推理 "+fmt(reason)
            self.detail.setText(f"输入含缓存 {fmt(cached)}    ·    {why}")
            if not codex:
                label = "本机 Antigravity · Gemini" if key=="gemini" else "本机 DeepSeek · 跨账户汇总"
                if not r.total:
                    label = "本期无记录，点「全部」查看历史"
                self.speed.setText(label + (" · 部分记录未读" if r.issues else ""))
                self.speed.setToolTip(note)
                return
            speed = r.prediction.replace("分钟每小时消耗 ", "分钟 · ").replace(" 个百分点", "%/h").replace("  ·  ", " · ")
            self.speed.setText(self.speed.fontMetrics().elidedText("5h  "+speed,Qt.ElideRight,303))
            self.speed.setToolTip(r.prediction)

    def rank_changed(self, i):
        self.group = i
        for j,b in enumerate(self.groups):
            b.setChecked(j==i)
        r = self.current
        data = [r.models,r.projects,r.sessions][i].most_common()
        scroll = self.table.verticalScrollBar().value()
        self.table.setRowCount(max(1,len(data)))
        if not data:
            self.table.clearContents()
            self.table.setItem(0,0,QTableWidgetItem("暂无排行明细"))
        for row,(name,value) in enumerate(data):
            label = name[:8]+"…"+name[-5:] if i==2 and len(name)>16 else name
            for col,text in enumerate([label,f"{value:,}",f"{value/r.total:.1%}"]):
                item = QTableWidgetItem(text)
                item.setToolTip(name)
                item.setTextAlignment((Qt.AlignRight if col else Qt.AlignLeft)|Qt.AlignVCenter)
                self.table.setItem(row,col,item)
        self.table.verticalScrollBar().setValue(scroll)

    def select_model(self, step):
        models = [k for k,_ in self.current.models.most_common()]
        if not step and self.model in models:
            self.estimate()
            return
        idx = models.index(self.model) if self.model in models else 0
        self.model = models[(idx+step)%len(models)] if models else ""
        self.name.setText(self.name.fontMetrics().elidedText(self.model or "无模型明细",Qt.ElideRight,220))
        self.name.setToolTip(self.model)
        for box,value in zip(self.boxes,self.prices.get(self.model,(0,0,0))):
            box.setEnabled(bool(self.model))
            box.blockSignals(True)
            box.setValue(value)
            box.blockSignals(False)
        self.estimate()

    def load_prices(self, cfg, save):
        raw = cfg.get("model_prices")
        if isinstance(raw, dict):
            self.prices = {k: list(v) for k,v in raw.items()
                           if isinstance(v, list) and len(v) == 3
                           and all(type(n) in (int,float) and 0 <= n <= 1000000 for n in v)}
        cfg["model_prices"] = self.prices
        self.save_prices = save

    def estimate(self):
        if not self.model:
            self.cost.clear()
            return
        prices = [box.value() for box in self.boxes]
        if prices != self.prices.get(self.model, [0, 0, 0]):
            self.prices[self.model] = prices
            if self.save_prices and not self.save_prices():
                self.cost.setText("单价未保存 · 请检查目录写入权限")
                return
        cost = sum(v*n for v,n in zip(prices,self.current.billable[self.model]))/1_000_000
        self.cost.setText(f"估算 {cost:,.5f}   ·   {fmt(self.current.models[self.model])} tokens"
                          if any(prices) else "输入单价即可估算，免费项填 0")
