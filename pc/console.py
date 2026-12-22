"""Run with python pc/console.py. No CAN driver needed on PC."""
import csv
import json
import sys
import time
from collections import deque
from pathlib import Path

from PyQt5 import QtCore as C, QtGui as G, QtWidgets as W
from wire import Link


def compact(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def flatten(obj, prefix=""):
    for key, val in obj.items():
        name = prefix + key
        if isinstance(val, dict):
            yield from flatten(val, name + ".")
        else:
            yield name, val


def button(title, slot):
    b = W.QPushButton(title)
    b.clicked.connect(slot)
    return b


def row(*items):
    layout = W.QHBoxLayout()
    for widget in items:
        layout.addWidget(widget)
    return layout


def editor(field):
    kind = field["type"]
    v = field.get("value", field.get("default"))
    if kind in ("int", "double"):
        widget = W.QSpinBox() if kind == "int" else W.QDoubleSpinBox()
        if kind == "double":
            widget.setDecimals(6)
        widget.setRange(field["min"], field["max"])
        widget.setValue(field["min"] if v is None else v)
        widget.setSuffix(" " + field.get("unit", ""))
        return widget, widget.value
    if kind == "string":
        widget = W.QLineEdit(v or "")
        widget.setMaxLength(256)
        return widget, widget.text
    if kind == "bool":
        widget = W.QCheckBox()
        widget.setChecked(bool(v))
        return widget, widget.isChecked
    if kind == "enum":
        widget = W.QComboBox()
        for x in field["options"]:
            widget.addItem(str(x), x)
        widget.setCurrentIndex(max(0, widget.findData(v)))
        return widget, widget.currentData
    raise ValueError("不支持的类型 " + kind)


class Plot(W.QWidget):
    def __init__(self):
        super().__init__()
        self.values = deque(maxlen=600)
        self.setMinimumHeight(165)

    def paintEvent(self, _):
        p = G.QPainter(self)
        p.fillRect(self.rect(), G.QColor("#102339"))
        p.setPen(G.QColor("#395069"))
        for i in range(1, 5):
            p.drawLine(0, self.height()*i//5, self.width(), self.height()*i//5)
        if not self.values:
            return
        pts = list(self.values)
        lo, hi = min(y for _, y in pts), max(y for _, y in pts)
        span = max(1, pts[-1][0] - pts[0][0])
        p.setPen(G.QColor("#dbeafe"))
        p.drawText(12, 20, f"当前 {pts[-1][1]:g}    范围 {lo:g} ~ {hi:g}    {span/1000:.1f} s")
        p.setPen(G.QPen(G.QColor("#43e3c2"), 2))
        p.drawPolyline(G.QPolygonF([
            C.QPointF(10+(x-pts[0][0])/span*(self.width()-20),
                      36+(1-(y-lo)/(hi-lo) if hi>lo else .5)*(self.height()-50))
            for x, y in pts]))


class Console(W.QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("FW-mini-pro   /   车载服务调试台")
        self.resize(1120, 780)
        self.link = Link()
        self.req = self.link.request
        self.action = ""
        self.record = None
        self.steps = []
        self.readers = {}
        self.topics = {}
        self.specs = {}
        self.pending_start = False
        self.keep = C.QTimer(self)
        self.keep.timeout.connect(lambda: self.req("KEEPALIVE", action_id=self.action))
        self.poll = C.QTimer(self)
        self.poll.timeout.connect(lambda: self.req("system.get_status"))
        root = W.QVBoxLayout(self)
        root.setContentsMargins(18, 14, 18, 14)
        self.host = W.QLineEdit("127.0.0.1")
        self.port = W.QSpinBox()
        self.port.setRange(1, 65535)
        self.port.setValue(9527)
        self.connect_btn = button("连接", self.toggle)
        self.status = W.QLabel()
        self.status.setTextFormat(C.Qt.PlainText)
        self.status.setObjectName("banner")
        self.action_label = W.QLabel()
        self.stop_btn = button("停止", lambda: self.end("STOP"))
        self.stop_btn.setObjectName("stop")
        self.release = button("释放", lambda: self.end("RELEASE"))
        root.addLayout(row(W.QLabel("车端地址"), self.host, self.port, self.connect_btn,
                           self.action_label, self.stop_btn, self.release))
        root.addWidget(self.status)
        split = W.QSplitter()
        root.addWidget(split, 1)
        left = W.QWidget()
        controls = W.QVBoxLayout(left)
        controls.setContentsMargins(0, 0, 10, 0)
        split.addWidget(left)
        self.commands = W.QComboBox()
        self.commands.currentIndexChanged.connect(self.build_form)
        controls.addLayout(row(self.commands, button("重新发现", self.discover)))
        self.form = W.QFormLayout()
        form_box = W.QWidget()
        form_box.setLayout(self.form)
        scroll = W.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(form_box)
        controls.addWidget(scroll, 1)
        self.mode = W.QComboBox()
        self.duration = W.QSpinBox()
        self.duration.setRange(100, 600000)
        self.duration.setValue(2000)
        self.duration.setSuffix(" ms")
        self.mode.currentIndexChanged.connect(self.sync)
        controls.addLayout(row(self.mode, self.duration))
        self.run = button("执行", self.execute)
        self.update_btn = button("更新参数", self.change)
        self.append_btn = button("追加定时步", self.append_step)
        controls.addLayout(row(self.run, self.update_btn, self.append_btn))
        controls.addWidget(W.QLabel("动作序列   /   一次提交，车端计时"))
        self.queue = W.QListWidget()
        controls.addWidget(self.queue, 1)
        self.play = button("运行序列", lambda: self.start(self.steps))
        controls.addLayout(row(button("删除选中", self.remove_step),
                               button("保存", self.save), button("载入", self.load), self.play))
        tabs = W.QTabWidget()
        split.addWidget(tabs)
        monitor = W.QWidget()
        layout = W.QVBoxLayout(monitor)
        self.fields = W.QComboBox()
        self.plot = Plot()
        self.fields.currentTextChanged.connect(self.clear_plot)
        self.csv_btn = button("记录 CSV", self.toggle_csv)
        layout.addLayout(row(self.fields, self.csv_btn))
        layout.addWidget(self.plot)
        self.tree = W.QTreeWidget()
        self.tree.setHeaderLabels(["数据项", "最新值", "车端时间 ms"])
        self.tree.setColumnWidth(0, 260)
        layout.addWidget(self.tree)
        self.nodes = {}
        self.last_sample = {}
        self.age_watch = C.QTimer(self)
        self.age_watch.timeout.connect(self.mark_stale)
        self.age_watch.start(500)
        tabs.addTab(monitor, "实时监测")
        sub = W.QWidget()
        self.sub_form = W.QFormLayout(sub)
        self.sub_form.addRow(button("应用订阅 · 0 Hz 取消", self.subscribe))
        tabs.addTab(sub, "订阅频率")
        self.parameter_box = W.QWidget()
        self.param_form = W.QFormLayout(self.parameter_box)
        tabs.addTab(self.parameter_box, "车端参数")
        self.detail = W.QPlainTextEdit()
        self.detail.setReadOnly(True)
        tabs.addTab(self.detail, "应答详情")
        split.setSizes([420, 640])
        self.log = W.QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(300)
        self.log.setMaximumHeight(115)
        root.addWidget(self.log)
        self.link.online.connect(self.connected)
        self.link.note.connect(self.note)
        self.link.message.connect(self.receive)
        self.connected(False)

    def note(self, text):
        self.log.appendPlainText(time.strftime("%H:%M:%S  ") + text)

    def mark_stale(self):
        for name, stamp in self.last_sample.items():
            if time.monotonic() - stamp > 2.5:
                self.nodes[name].setText(1, "已过期")
                if self.fields.currentText() == name:
                    self.clear_plot()

    def toggle(self):
        if self.connect_btn.text() != "连接":
            self.link.drop("主动断开")
        else:
            self.connect_btn.setText("取消连接")
            self.link.sock.connectToHost(self.host.text().strip(), self.port.value())

    def connected(self, state):
        self.connect_btn.setText("断开" if state else "连接")
        self.status.setText("正在发现设备…" if state else "离线   /   无有效反馈")
        self.poll.stop()
        self.reset_action()
        self.commands.clear()
        self.specs.clear()
        self.topics.clear()
        self.tree.clear()
        self.nodes.clear()
        self.last_sample.clear()
        self.fields.clear()
        self.detail.clear()
        for form, count in [(self.sub_form, 1), (self.param_form, 0)]:
            while form.rowCount() > count:
                form.removeRow(count)
        if state:
            self.discover()
            self.poll.start(2000)
        elif self.record:
            self.toggle_csv()
        self.sync()

    def discover(self):
        for name in ("get_status", "list_commands", "list_topics", "list_parameters"):
            self.req("system." + name)

    def build_form(self):
        while self.form.rowCount():
            self.form.removeRow(0)
        self.readers.clear()
        self.mode.clear()
        spec = self.commands.currentData() or {}
        try:
            for f in spec.get("params", []):
                w, self.readers[f["name"]] = editor(f)
                self.form.addRow(f.get("title", f["name"]), w)
            for mode in spec.get("modes", []):
                label = {"once":"单次", "timed":"定时", "continuous":"持续"}.get(mode)
                if label:
                    self.mode.addItem(label, mode)
            if not spec.get("available", True):
                self.form.addRow(W.QLabel(str(spec.get("reason"))))
        except (ValueError, KeyError, TypeError) as e:
            self.note(str(e))
        self.sync()

    def sync(self):
        spec = self.commands.currentData() or {}
        timed = self.mode.currentData() == "timed"
        self.duration.setEnabled(timed)
        idle = not self.action and not self.pending_start
        ready = bool(self.mode.currentData() and spec.get("available", False))
        self.run.setEnabled(ready and idle)
        self.append_btn.setEnabled(ready and timed)
        self.play.setEnabled(bool(self.steps and self.specs and idle))
        self.stop_btn.setEnabled(bool(self.action))
        self.release.setEnabled(bool(self.action))
        self.update_btn.setEnabled(bool(self.action and spec.get("allow_update")
                                        and spec.get("name")==self.running_name))

    def args(self):
        return {k: get() for k, get in self.readers.items()}

    def step(self):
        return dict(name=self.commands.currentData()["name"], args=self.args(),
                    duration_ms=self.duration.value() if self.mode.currentData()=="timed" else 0)

    def execute(self):
        if self.mode.currentData()=="once":
            self.req(self.commands.currentData()["name"], **self.args())
        else:
            self.start([self.step()])

    def start(self, steps):
        if not steps or self.action or self.pending_start:
            return
        for step in steps:
            spec = self.specs.get(step["name"], {})
            mode = "timed" if step["duration_ms"] else "continuous"
            if mode not in spec.get("modes", []) or not spec.get("available"):
                self.note("步骤不可用 " + step["name"])
                return
        self.running_name = steps[0]["name"] if len(steps)==1 else None
        self.pending_start = True
        self.sync()
        self.req("START", steps=steps)

    def change(self):
        self.req("UPDATE", action_id=self.action, args=self.args())

    def end(self, cmd):
        self.keep.stop()
        self.req(cmd, action_id=self.action)

    def reset_action(self):
        self.keep.stop()
        self.pending_start = False
        self.action = self.running_name = ""
        self.action_label.setText("未执行")
        self.sync()

    def refresh_steps(self):
        self.queue.clear()
        for i, step in enumerate(self.steps, 1):
            self.queue.addItem(f"{i}. {step['name']}   {step['duration_ms']} ms   {compact(step['args'])}")
        self.sync()

    def append_step(self):
        if len(self.steps)<64:
            self.steps.append(self.step())
            self.refresh_steps()

    def remove_step(self):
        i = self.queue.currentRow()
        if i>=0:
            self.steps.pop(i)
            self.refresh_steps()

    def save(self):
        path, _ = W.QFileDialog.getSaveFileName(self,"保存预设","steps.json","JSON (*.json)")
        if path:
            try:
                Path(path).write_text(compact(self.steps), encoding="utf8")
            except OSError as e:
                self.note(str(e))

    def load(self):
        path, _ = W.QFileDialog.getOpenFileName(self,"载入预设","","JSON (*.json)")
        if path:
            try:
                steps = json.loads(Path(path).read_text(encoding="utf-8-sig"))
                if not isinstance(steps,list) or len(steps)>64 or not all(
                    isinstance(x,dict) and isinstance(x["name"],str) and isinstance(x["args"],dict)
                    and type(x["duration_ms"]) is int and 100<=x["duration_ms"]<=600000 for x in steps):
                    raise ValueError("无效的定时序列")
                self.steps = steps
                self.refresh_steps()
            except (OSError,ValueError,KeyError,TypeError,RecursionError) as e:
                self.note(str(e))

    def subscribe(self):
        self.req("subscribe", topics=[dict(name=n,hz=w.value()) for n,w in self.topics.items() if w.value()])

    def clear_plot(self):
        self.plot.values.clear()
        self.plot.update()

    def toggle_csv(self):
        if self.record:
            stream, self.record = self.record, None
            self.csv_btn.setText("记录 CSV")
            try:
                stream.close()
            except OSError as e:
                self.note(str(e))
            return
        path, _ = W.QFileDialog.getSaveFileName(self,"订阅记录","telemetry.csv","CSV (*.csv)")
        if path:
            try:
                self.record = open(path,"w",newline="",encoding="utf-8-sig")
                self.writer = csv.writer(self.record)
                self.writer.writerow(["pc_unix_s","server_ms","topic","data_json"])
                self.csv_btn.setText("停止记录")
            except OSError as e:
                self.note(str(e))
                if self.record:
                    self.toggle_csv()

    def sample(self, msg):
        topic, stamp, values = msg["topic"], msg["t_ms"], msg["data"]
        if self.record:
            try:
                self.writer.writerow([time.time(),stamp,topic,compact(values)])
            except OSError as e:
                self.note(str(e))
                self.toggle_csv()
        for name, val in flatten(values, topic+"."):
            self.last_sample[name] = time.monotonic()
            if name not in self.nodes:
                self.nodes[name] = W.QTreeWidgetItem(self.tree,[name])
            node = self.nodes[name]
            parts = name[len(topic)+1:].split(".")
            if (len(parts)==2 and isinstance(values.get(parts[0]),dict)
                    and values[parts[0]].get("valid") is False
                    and parts[1] not in ("valid","age_ms")):
                node.setText(1, "无效")
                if self.fields.currentText()==name:
                    self.clear_plot()
                continue
            node.setText(1,str(val))
            node.setText(2,str(stamp))
            if type(val) in (float,int):
                if self.fields.findText(name)<0:
                    self.fields.addItem(name)
                if self.fields.currentText()==name:
                    self.plot.values.append((stamp,val))
                    self.plot.update()

    def receive(self, cmd, msg):
        try:
            self.handle(cmd,msg)
        except (ValueError,TypeError,KeyError,AttributeError,OverflowError) as e:
            self.link.drop("协议字段错误 " + str(e))

    def handle(self, cmd, msg):
        if cmd=="@state":
            self.sample(msg)
            return
        if cmd=="@event":
            if msg.get("action_id")==self.action:
                self.reset_action()
            self.note(compact(msg))
            return
        if not msg.get("ok"):
            self.note(cmd+"   "+compact(msg))
            if cmd in ("START","STOP","KEEPALIVE","RELEASE"):
                self.reset_action()
            return
        data = msg["data"]
        if cmd=="system.get_status":
            if (self.commands.currentData() or {}).get("name")=="system.get_status":
                self.detail.setPlainText(json.dumps(msg,indent=2,ensure_ascii=False))
            self.status.setText("{}   |   {}   |   {}   |   CAN {} · {}   |   SV200 {}   |   运行 {:.1f} s".format(
                data["host"], data["arch"],data["mode"], data["can"] or "未配置",
                data["can_error"] or ("反馈有效" if data["chassis_valid"] else "反馈未知"),
                data["sv200"],data["uptime_ms"]/1000))
            return
        if cmd=="KEEPALIVE":
            if self.action:
                self.action_label.setText(f"模拟执行 · 第 {data['step']} 步")
            return
        if cmd=="system.list_commands":
            self.commands.clear()
            self.specs = {s["name"]:s for s in data["items"]}
            for n,s in self.specs.items():
                if n!="parameter.set" and not n.startswith("system.list_"):
                    self.commands.addItem(s["title"]+"  ·  "+n,s)
            self.sync()
        elif cmd=="system.list_topics":
            while self.sub_form.rowCount()>1:
                self.sub_form.removeRow(1)
            self.topics.clear()
            for s in data["items"]:
                w = W.QSpinBox()
                w.setRange(0,s["max_hz"])
                w.setSuffix(" Hz")
                w.setValue({"chassis.state":10,"chassis.control":5,"demo.state":10,
                            "system.status":1,"sv200.state":2}.get(s["name"],0))
                self.topics[s["name"]] = w
                self.sub_form.addRow(s["name"],w)
            self.subscribe()
        elif cmd=="subscribe":
            self.tree.clear()
            self.nodes.clear()
            self.last_sample.clear()
            self.fields.clear()
        elif cmd=="system.list_parameters":
            while self.param_form.rowCount():
                self.param_form.removeRow(0)
            for f in data["items"]:
                w,get = editor(f)
                n = f["name"]
                send = button("写入", lambda _,key=n,read=get:self.req("parameter.set",name=key,value=read()))
                send.setEnabled(f.get("writable",False))
                self.param_form.addRow(f["title"],row(w,send))
        elif cmd=="parameter.set":
            self.req("system.list_parameters")
        elif cmd=="START":
            self.pending_start = False
            self.action = msg["data"]["action_id"]
            self.keep.start(max(20,int(data["refresh_ms"])))
            self.action_label.setText("模拟执行中")
            self.sync()
        elif cmd in ("STOP","RELEASE"):
            self.reset_action()
        self.detail.setPlainText(json.dumps(msg,indent=2,ensure_ascii=False))
        self.note(cmd+"    "+compact(data)[:180])

    def closeEvent(self,event):
        if self.action:
            self.end("STOP")
        self.link.sock.disconnectFromHost()
        if self.record:
            self.toggle_csv()
        event.accept()


if __name__ == "__main__":
    app = W.QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setStyleSheet("""
        QWidget { font-size: 14px; color:#163049; }
        QLineEdit,QSpinBox,QDoubleSpinBox,QComboBox,QPushButton { padding:6px; }
        QPushButton { background:#155a92; color:white; border-radius:4px; }
        QPushButton:hover { background:#1175ad; }
        QPushButton#stop { background:#b63537; }
        QPushButton:disabled { background:#b4bfca; color:#edf1f5; }
        QLabel#banner { background:#102339; color:#8ee5d4; padding:12px; }
        QTabBar::tab { padding:9px 14px; }
        QTreeWidget,QListWidget,QPlainTextEdit { border:1px solid #bdcddd; }
    """)
    win = Console()
    win.show()
    sys.exit(app.exec_())
