"""PyQt5 UI for chassis_probe. Run python chassis_ui.py or python chassis_probe.py."""
import math
import os
import sys
import time
from pathlib import Path
from queue import Queue, Empty
from threading import Event
from types import SimpleNamespace

from PyQt5 import QtCore as C, QtGui as G, QtWidgets as W
import chassis_probe as core


TASKS = {
    "monitor": ("只读监听", ()),
    "manual": ("手动 CAN 收发", ()),
    "sequence": ("直行 → 停稳 → 预转 → 横移", ()),
    "body-turn": ("车体速度 · 4T4D / 06", ("vx", "wz")),
    "body-crab": ("车体速度 · 平移 / 08", ("vx", "vy")),
    "wheel-turn": ("虚拟轮 · 4T4D / 05", ("speed", "angle")),
    "wheel-crab": ("虚拟轮 · 平移 / 07", ("speed", "angle")),
}
FIELDS = {
    "vx": ("纵向速度", " m/s", .3, .08),
    "vy": ("左向速度", " m/s", .3, .08),
    "wz": ("偏航角速度", " °/s", 30, 0),
    "speed": ("虚拟轮速度", " m/s", .3, .08),
    "angle": ("虚拟轮角度", " °", 90, 0),
}


def command_text(cmd):
    if cmd is None:
        return "—"
    if cmd.can_id == core.BODY:
        fields = f"vx {cmd.speed:+.3f} m/s    vy {cmd.side:+.3f} m/s    ωz {cmd.angle:+.2f} °/s"
    else:
        fields = f"轮速 {cmd.speed:+.3f} m/s    转角 {cmd.angle:+.2f} °"
    return f"{cmd.can_id:08X}   档位 {cmd.gear:02d}    {fields}"


class DisplayTrial(core.Trial):
    """CAN stays in the worker thread. Only immutable-by-convention snapshots cross to Qt."""
    def __init__(self, bus, simulated, worker):
        super().__init__(bus, simulated)
        self.worker = worker
        self.next_refresh = 0
        self.cleaning = False
        self.last_frame = {}
        self.raw_request = None

    def record(self, direction, fid=None, data=b"", note="", gap=None):
        super().record(direction, fid, data, note, gap)
        if direction in ("TX", "RX"):
            self.last_frame[direction] = f"{note} {fid:08X}   {data.hex(' ').upper()}".strip()
        else:
            self.worker.step_event.emit(self.rows[-1][0], direction, note)

    def refresh(self):
        self.worker.snapshot.emit({fid: self.fresh(fid) for fid in core.IDS},
                                  self.raw_request or command_text(self.last_cmd), dict(self.last_frame), self.max_gap)

    def manual(self, seconds):
        self.mark("手动 CAN")
        end = time.perf_counter() + seconds
        self.worker.send_ready.emit()
        while time.perf_counter() < end and not self.worker.cancelled.is_set():
            self.receive()
            try:
                frame = self.worker.outbox.get_nowait()
            except Empty:
                self.pace()
                continue
            if self.worker.cancelled.is_set():
                self.record("END TX", note="待发帧已取消 " + frame.description)
                break
            self.bus.send(frame.can_id, frame.data, frame.extended)
            now = time.perf_counter()
            gap = None if self.last_tx is None else (now - self.last_tx) * 1000
            self.last_tx = now
            if gap is not None:
                self.max_gap = max(self.max_gap, gap)
            self.raw_request = frame.description
            self.record("TX", frame.can_id, frame.data, "EXT" if frame.extended else "STD", gap)
            self.record("SENT", note=frame.description)
            self.worker.send_ready.emit()
            self.pace()

    def receive(self):
        if self.worker.cancelled.is_set() and not self.cleaning and self.stage != "手动 CAN":
            raise RuntimeError("操作员停止")
        super().receive()
        if time.perf_counter() >= self.next_refresh:
            self.refresh()
            self.next_refresh = time.perf_counter() + .10

    def cleanup(self):
        self.cleaning = True
        try:
            super().cleanup()
        finally:
            self.refresh()


class Worker(C.QThread):
    send_ready = C.pyqtSignal()
    step_event = C.pyqtSignal(float, str, str)
    snapshot = C.pyqtSignal(object, str, object, float)
    log_file = C.pyqtSignal(str)
    result = C.pyqtSignal(str)

    def __init__(self, args):
        super().__init__()
        self.args = args
        self.cancelled = Event()
        self.outbox = Queue(maxsize=1)
        self.trial = None

    def make_trial(self, bus, simulated):
        self.trial = DisplayTrial(bus, simulated, self)
        return self.trial

    def run(self):
        try:
            rc = core.run_probe(self.args, self.make_trial, lambda p: self.log_file.emit(str(p)))
            if self.trial:
                self.trial.refresh()
            message = "完成" if rc == 0 else "已中止"
            if self.trial and self.trial.last_cmd is not None:
                message += " · " + ("反馈近零" if self.trial.stopped() else "停稳未确认")
        except Exception as exc:
            message = f"运行失败 · {exc}"
            if isinstance(exc, ModuleNotFoundError) and exc.name == "can":
                message = "缺少实车适配依赖，请运行 python -m pip install python-can"
        self.result.emit(message)


class Window(W.QMainWindow):
    def __init__(self, log_dir=None):
        super().__init__()
        self.setWindowTitle("FW-mini-pro 底盘验证工具")
        self.resize(1080, 740)
        self.worker = None
        self.closing = False
        self.log_dir = Path(log_dir or Path(__file__).resolve().parent / "can_logs")
        self.setStyleSheet("""
            QMainWindow, QWidget#page {background:#f2f5f6;color:#173543;}
            QGroupBox {background:white;border:1px solid #c8d6da;border-radius:6px;
                margin-top:10px;padding:11px 7px 5px;}
            QGroupBox::title {subcontrol-origin:margin;left:11px;padding:0 4px;color:#245965;}
            QLineEdit,QComboBox,QDoubleSpinBox {padding:4px;min-height:19px;}
            QPushButton {padding:6px 12px;} QPushButton#start {background:#145968;color:white;
                border:0;border-radius:4px;} QPushButton#start:disabled {background:#739197;}
            QLabel#title {font-size:22px;font-weight:600;color:#193f4b;}
            QPlainTextEdit {background:#f7f9fa;border:1px solid #d8e1e4;}
        """)
        page = W.QWidget(objectName="page")
        self.setCentralWidget(page)
        root = W.QVBoxLayout(page)
        root.setContentsMargins(16,12,16,12)
        top = W.QHBoxLayout()
        top.addWidget(W.QLabel("底盘运动验证",objectName="title"))
        top.addStretch()
        self.status = W.QLabel("待运行")
        top.addWidget(self.status)
        root.addLayout(top)
        columns = W.QHBoxLayout()
        root.addLayout(columns,1)
        left = W.QVBoxLayout()
        right = W.QVBoxLayout()
        columns.addLayout(left, 2)
        columns.addLayout(right, 3)
        self.connection = W.QGroupBox("连接")
        left.addWidget(self.connection)
        form = W.QFormLayout(self.connection)
        self.backend = W.QComboBox()
        for label, value in [("模拟底盘","demo"),("实车 CAN","can")]:
            self.backend.addItem(label,value)
        form.addRow("数据源", self.backend)
        self.interface = W.QComboBox()
        self.interface.setEditable(True)
        self.interface.addItems(["socketcan","pcan"])
        self.interface.setCurrentText("pcan" if os.name=="nt" else "socketcan")
        self.channel = W.QLineEdit()
        form.addRow("CAN 接口",self.interface)
        form.addRow("通道",self.channel)
        self.settings = W.QGroupBox("验证任务")
        left.addWidget(self.settings)
        self.form = W.QFormLayout(self.settings)
        self.task = W.QComboBox()
        for key,(name,_) in TASKS.items():
            self.task.addItem(name,key)
        self.form.addRow("任务",self.task)
        self.duration = W.QDoubleSpinBox()
        self.duration.setDecimals(1)
        self.duration.setSuffix(" s")
        self.form.addRow("时长 / 每运动段",self.duration)
        self.inputs = {}
        for key,(label,unit,limit,default) in FIELDS.items():
            box = W.QDoubleSpinBox()
            box.setDecimals(3 if limit<1 else 2)
            box.setRange(-limit,limit)
            box.setSuffix(unit)
            box.setSingleStep(.01 if limit<1 else 1)
            box.setValue(default)
            self.inputs[key] = box
            self.form.addRow(label,box)
        self.fault = W.QCheckBox("模拟四轮转角卡住")
        self.form.addRow(self.fault)
        self.hint = W.QLabel()
        self.hint.setWordWrap(True)
        self.form.addRow(self.hint)
        self.manual_box = W.QGroupBox("手动数据帧")
        left.addWidget(self.manual_box)
        manual_form = W.QFormLayout(self.manual_box)
        self.frame_format = W.QComboBox()
        self.frame_format.addItems(["扩展帧 · 29 位", "标准帧 · 11 位"])
        self.raw_id = W.QLineEdit("18C4D1D0")
        self.raw_data = W.QLineEdit("06 00 00 00 00 00 10 16")
        self.preview = W.QLabel()
        self.preview.setWordWrap(True)
        self.send_btn = W.QPushButton("发送一帧")
        self.can_send = False
        manual_form.addRow("帧格式", self.frame_format)
        manual_form.addRow("CAN ID（HEX）", self.raw_id)
        manual_form.addRow("数据（HEX）", self.raw_data)
        manual_form.addRow(self.preview)
        manual_form.addRow(self.send_btn)
        self.frame_format.currentIndexChanged.connect(self.update_preview)
        self.raw_id.textChanged.connect(self.update_preview)
        self.raw_data.textChanged.connect(self.update_preview)
        self.send_btn.clicked.connect(self.send_manual)
        self.start_btn = W.QPushButton("开始监听",objectName="start")
        self.stop_btn = W.QPushButton("停止")
        self.stop_btn.setEnabled(False)
        actions = W.QHBoxLayout()
        actions.addWidget(self.start_btn,1)
        actions.addWidget(self.stop_btn)
        left.addLayout(actions)
        left.addStretch()
        fb = W.QGroupBox("车端反馈")
        right.addWidget(fb)
        telemetry = W.QFormLayout(fb)
        self.values = {}
        for key,title in [("request","最近发送"),("body","车体 D1EF"),("wheel","虚拟轮 D2EF"),
                          ("front","前轮角 · 左 / 右"),("rear","后轮角 · 左 / 右"),
                          ("speed","轮速 · 左前 / 左后 / 右后 / 右前"),("io","控制权与联锁"),
                          ("TX","最近 TX 原帧"),("RX","最近 RX 原帧"),("gap","最大 TX 间隔")]:
            value=W.QLabel("—")
            value.setWordWrap(True)
            value.setTextInteractionFlags(C.Qt.TextSelectableByMouse)
            telemetry.addRow(title,value)
            self.values[key]=value
        events = W.QGroupBox("执行步骤")
        right.addWidget(events,1)
        log = W.QVBoxLayout(events)
        self.stage = W.QLabel("待运行")
        self.stage.setWordWrap(True)
        self.history = W.QPlainTextEdit()
        self.history.setReadOnly(True)
        log.addWidget(self.stage)
        log.addWidget(self.history,1)
        foot=W.QHBoxLayout()
        self.log_path=W.QLabel("CSV 将保存至 "+str(self.log_dir))
        self.log_path.setWordWrap(True)
        self.log_path.setTextInteractionFlags(C.Qt.TextSelectableByMouse)
        self.open_log=W.QPushButton("打开日志目录")
        foot.addWidget(self.log_path,1)
        foot.addWidget(self.open_log)
        root.addLayout(foot)
        self.open_log.clicked.connect(self.open_folder)
        self.task.currentIndexChanged.connect(self.change_task)
        self.backend.currentIndexChanged.connect(self.change_backend)
        self.interface.currentTextChanged.connect(self.change_interface)
        self.start_btn.clicked.connect(self.start)
        self.stop_btn.clicked.connect(self.stop)
        self.change_interface(self.interface.currentText())
        self.change_task()
        self.change_backend()

    def raw_frame(self):
        return core.parse_raw_frame(self.raw_id.text(), self.raw_data.text(),
                                    self.frame_format.currentIndex() == 0)

    def update_preview(self):
        try:
            frame = self.raw_frame()
        except ValueError as exc:
            self.preview.setText(str(exc))
            self.send_btn.setEnabled(False)
            return
        parts = [f"DLC {len(frame.data)}"]
        if frame.extended and frame.can_id in (core.BODY, core.STEER):
            if len(frame.data) != 8:
                parts.append("底盘控制协议要求 8 字节")
            else:
                d = core.decode(frame.can_id, frame.data)
                parts.append(f"BCC 应为 {core.bcc(frame.data[:7]):02X}")
                if d["valid"]:
                    cmd = (core.body(d["gear"], d["vx"], d["wz"], d["vy"])
                           if frame.can_id == core.BODY else core.wheel(d["gear"], d["speed"], d["angle"]))
                    parts.extend([f"计数 {d['counter']}", command_text(cmd)])
                else:
                    parts.append("当前 BCC 不匹配，发送时保留输入值")
        self.preview.setText("  ·  ".join(parts))
        self.send_btn.setEnabled(self.can_send)

    def allow_send(self):
        self.can_send = self.worker is not None and not self.worker.cancelled.is_set()
        self.update_preview()

    def send_manual(self):
        if not self.can_send or self.worker is None:
            return
        frame = self.raw_frame()
        self.can_send = False
        self.send_btn.setEnabled(False)
        self.worker.outbox.put_nowait(frame)

    def change_interface(self, interface):
        presets={"pcan":"PCAN_USBBUS1","socketcan":"can0"}
        self.channel.setText(presets.get(interface,""))

    def change_backend(self):
        demo=self.backend.currentData()=="demo"
        for box in (self.interface,self.channel):
            box.setEnabled(not demo)
        self.fault.setVisible(demo and self.task.currentData()=="sequence")

    def change_task(self):
        task=self.task.currentData()
        monitor=task=="monitor"
        manual=task=="manual"
        self.manual_box.setVisible(manual)
        self.update_preview()
        self.duration.setRange(.1 if monitor or manual else .4,120 if monitor or manual else 5)
        self.duration.setValue(120 if manual else 10 if monitor else 1)
        for key,box in self.inputs.items():
            visible=key in TASKS[task][1]
            box.setVisible(visible)
            self.form.labelForField(box).setVisible(visible)
        self.start_btn.setText("打开手动通道" if manual else "开始监听" if monitor else "运行测试")
        if manual:
            hint="打开后可连续编辑，每次点击仅原样发送一帧。计数与 BCC 由你填写。结束监听不会补发停车帧。"
        elif monitor:
            hint="只接收 CAN 状态反馈。缺失或过期字段显示为 —。"
        elif task=="sequence":
            hint="直行与左移均为 0.10 m/s。预转时四轮均须达到 +90° ±2°，车辆停稳且反馈档位为 07，持续 200 ms 才开始横移。"
        else:
            hint="先零速切档，确认目标档位和停稳后开始点动计时。结束时发送零速并检查停稳。正角向左，负速度为反向。"
        self.hint.setText(hint)
        self.change_backend()

    def start(self):
        if self.worker is not None:
            return
        task=self.task.currentData()
        demo=self.backend.currentData()=="demo"
        params={k:(b.value() if k in TASKS[task][1] else None) for k,b in self.inputs.items()}
        if math.hypot(params["vx"] or 0,params["vy"] or 0)>.3:
            self.status.setText("合成速度需 ≤ 0.30 m/s")
            return
        if not demo and not (self.interface.currentText().strip() and self.channel.text().strip()):
            self.status.setText("请填写 CAN 接口和通道")
            return
        args=SimpleNamespace(backend="demo" if demo else "can",task=task,
            interface=self.interface.currentText().strip(),channel=self.channel.text().strip(),
            seconds=self.duration.value(),log_dir=self.log_dir,
            fault="stuck-angle" if demo and task=="sequence" and self.fault.isChecked() else None,**params)
        self.history.clear()
        for value in self.values.values():
            value.setText("—")
        self.log_path.setText("正在打开接口…")
        self.stage.setText("正在连接")
        self.status.setText(("模拟底盘" if demo else "实车 CAN")+" · "+TASKS[task][0])
        self.worker=Worker(args)
        self.worker.send_ready.connect(self.allow_send)
        self.worker.snapshot.connect(self.update_readings)
        self.worker.step_event.connect(self.on_event)
        self.worker.log_file.connect(self.log_path.setText)
        self.worker.result.connect(self.on_result)
        self.worker.finished.connect(self.finished)
        for box in (self.connection,self.settings,self.start_btn):
            box.setEnabled(False)
        self.stop_btn.setEnabled(True)
        self.worker.start()

    def on_result(self,text):
        self.status.setText(text)
        self.stage.setText(text+" · 显示最后快照")
        self.history.appendPlainText(text)
        if self.log_path.text()=="正在打开接口…":
            self.log_path.setText("未建立日志")

    def stop(self):
        if self.worker:
            self.can_send = False
            self.send_btn.setEnabled(False)
            self.stop_btn.setEnabled(False)
            self.worker.cancelled.set()
            self.status.setText("正在停止并保存记录…")

    def finished(self):
        worker,self.worker=self.worker,None
        if not worker.outbox.empty():
            self.history.appendPlainText("通道已关闭，待发帧未发送")
        self.can_send = False
        self.send_btn.setEnabled(False)
        worker.deleteLater()
        self.stop_btn.setEnabled(False)
        for box in (self.connection,self.settings,self.start_btn):
            box.setEnabled(True)
        if self.closing:
            self.close()

    def on_event(self,t,kind,text):
        text=TASKS.get(text,(text,))[0]
        self.history.appendPlainText(f"{t:6.2f} s   {kind}   {text}")
        self.stage.setText(text)

    def update_readings(self,fb,request,frames,gap):
        b,w,io=fb[core.BODY_FB],fb[core.STEER_FB],fb[core.IO]
        values={"request":request,"TX":frames.get("TX","—"),"RX":frames.get("RX","—"),
                "gap":f"{gap:.2f} ms" if gap else "—"}
        values["body"]=(f"档位 {b['gear']:02d}    vx {b['vx']:+.3f}    vy {b['vy']:+.3f} m/s    ωz {b['wz']:+.2f} °/s" if b else "—")
        values["wheel"]=(f"档位 {w['gear']:02d}    {w['speed']:+.3f} m/s    {w['angle']:+.2f} °" if w else "—")
        for key,fid in (("front",core.FRONT),("rear",core.REAR)):
            v=fb[fid]
            values[key]=f"{v['left']:+.2f}°    /    {v['right']:+.2f}°" if v else "—"
        values["speed"]=" / ".join(f"{fb[i]['speed']:+.3f}" if fb[i] else "—" for i in core.WHEELS)+"  m/s"
        values["io"]="—"
        if io:
            values["io"]=("遥控接管" if io["remote"] else "指令控制")+f"    急停 {io['estop']}    防撞 {io['bumper']}    充电 {io['charging']}"
        for key,value in values.items():
            self.values[key].setText(value)

    def open_folder(self):
        if self.log_dir.exists():
            G.QDesktopServices.openUrl(C.QUrl.fromLocalFile(str(self.log_dir.resolve())))
        else:
            self.status.setText("首次运行任务后生成日志目录")

    def closeEvent(self,event):
        if self.worker:
            event.ignore()
            self.closing=True
            self.stop()
        else:
            event.accept()


def launch():
    app=W.QApplication(sys.argv)
    app.setStyle("Fusion")
    window=Window()
    window.show()
    return app.exec_()


if __name__=="__main__":
    sys.exit(launch())
