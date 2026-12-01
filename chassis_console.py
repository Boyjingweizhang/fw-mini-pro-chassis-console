"""FW-mini-pro 常驻监听与动作编排台。运行 python chassis_console.py。"""
import csv
import math
import sys
import time
from collections import deque
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from queue import Empty, Queue
from threading import Event

from PyQt5 import QtCore as Qt, QtWidgets as W

import chassis_probe as p

IO_CMD = 0x18C4D7D0
GEARS = {0: "禁用", 1: "驻车", 2: "空档", 5: "4T4D", 6: "4T4D", 7: "横移", 8: "横移"}


def crab_direction(vx, vy):
    angle = math.degrees(math.atan2(vy,vx))
    return angle-180 if angle>90 else angle+180 if angle < -90 else angle


def command_label(c):
    family = "D1D0" if c.can_id == p.BODY else "D2D0"
    text = f"{family} · {c.gear:02d} {GEARS[c.gear]}"
    if c.gear == 6:
        return text + f"   vx {c.speed:+.3f} m/s   ωz {c.angle:+.2f} °/s"
    if c.gear == 8:
        return text + f"   vx {c.speed:+.3f}   vy {c.side:+.3f} m/s"
    if c.gear in (5,7):
        return text + f"   轮速 {c.speed:+.3f} m/s   轮角 {c.angle:+.2f}°"
    return text


@dataclass(frozen=True)
class Step:
    cmd: p.Command
    seconds: float
    wait: bool = False
    require_straight_start: bool = False
    ramp_seconds: float = 1.0
    preturn_seconds: float = 0.0
    preturn_rate: float = 0.0

    def command_at(self, elapsed):
        """对速度分量使用平滑起停曲线，整步计时包含两端，虚拟轮角保持不变。"""
        c = self.cmd
        if self.ramp_seconds == 0:
            return c if 0 <= elapsed < self.seconds else c.zero()
        span = min(self.ramp_seconds, self.seconds/2)
        if span <= 0:
            return c.zero()
        fraction = max(0.0, min(1.0, elapsed/span, (self.seconds-elapsed)/span))
        scale = (span/self.ramp_seconds)*fraction*fraction*(3-2*fraction)
        if scale == 1:
            return c
        vx, vy = c.speed*scale, c.side*scale
        if c.gear == 8 and c.speed and c.side:
            # 毫米/秒量化在低速时可能严重改变斜移方向。只选沿目标方向的可表示速度。
            dominant = max(abs(c.speed),abs(c.side))
            target = crab_direction(c.speed,c.side)
            for ticks in range(round(dominant*scale*1000),0,-1):
                x = round(ticks*c.speed/dominant)
                y = round(ticks*c.side/dominant)
                if abs(crab_direction(x,y)-target) <= p.ANGLE_TOL/2:
                    vx, vy = x/1000, y/1000
                    break
            else:
                vx = vy = 0
        angle = c.angle*scale if c.can_id == p.BODY else c.angle
        return p.Command(c.can_id,c.gear,vx,angle,vy)

    def label(self):
        target = command_label(self.cmd)
        moving = self.cmd.speed or self.cmd.side or (self.cmd.can_id == p.BODY and self.cmd.angle)
        ramp = f" · 起停各 {self.ramp_seconds:g} s" if moving else ""
        if moving and self.ramp_seconds == 0:
            ramp = " · 直接起停"
        if self.preturn_seconds:
            ramp += f" · 0°连续预转 {self.preturn_seconds:g} s"
        if self.preturn_rate:
            ramp += f" · 零速对轮 {self.preturn_rate:g} °/s"
        return f"{target}    {self.seconds:g} s{ramp}" + ("    停稳后等待下一步" if self.wait else "")


class DemoBus(p.Demo):
    def __init__(self):
        super().__init__(None)
        self.c = p.body(1)
        self.pulses = 0
        self.io = bytes([4,0,20])
        self.unlock_ack = False

    def send(self, fid, data, extended=True):
        if fid != IO_CMD:
            super().send(fid,data,extended)
            return
        if len(data) == 8 and p.bcc(data[:7]) == data[7]:
            self.unlock_ack |= bool(self.io[0]&2 and not data[0]&2)
            self.io = data[:3]

    def read(self):
        new_sample = not self.pending and time.perf_counter() >= self.due
        actual = self.c
        if actual.gear == 8:
            # 实车日志：08 档零向量会回正，非零向量用 ±90° 内等价轮向。
            speed = math.hypot(actual.speed, actual.side)
            target = math.degrees(math.atan2(actual.side,actual.speed)) if speed else 0
            if abs(target)>90:
                target -= math.copysign(180,target)
                speed = -speed
            self.c = p.wheel(8,speed,target)
        wheel_speed = self.c.speed
        try:
            frame = super().read()
        finally:
            self.c = actual
        if frame and frame.can_id == p.BODY_FB and actual.gear == 8:
            frame = p.RawFrame(p.BODY_FB,p.encode(actual,frame.data[6]>>4),True)
        if frame and frame.can_id == p.IO:
            header = bytes([(self.io[0]&5) | (2 if self.unlock_ack else 0)]) + self.io[1:]
            payload = header + frame.data[3:7]
            frame = p.RawFrame(p.IO, payload + bytes([p.bcc(payload)]), True)
        if new_sample and frame:
            self.pulses += round(wheel_speed * 100)
            for fid in p.WHEELS:
                data = (round(wheel_speed * 1000).to_bytes(2, "little", signed=True)
                        + self.pulses.to_bytes(4, "little", signed=True) + bytes([frame.data[6]]))
                self.pending.append((fid, data + bytes([p.bcc(data)])))
        return frame


class Controller(p.Trial):
    def __init__(self, bus, demo, writer):
        super().__init__(bus, demo)
        self.writer = writer
        self.stage = "monitor"
        self.reason = ""
        self.pending = deque()
        self.step = None
        self.entered = self.start
        self.stable_since = None
        self.last_external = -float("inf")
        self.last_counter = {}
        self.gaps = {}
        self.io_flags = None

    def record(self, direction, fid=None, data=b"", note="", gap=None):
        now = time.perf_counter()
        self.writer.writerow((round(now-self.start, 6), self.stage, direction,
                              f"{fid:08X}" if fid else "", data.hex(" "), note))
        if direction == "RX":
            if fid in (p.BODY, p.STEER):
                self.last_external = now
            if len(data) == 8 and p.bcc(data[:7]) == data[7]:
                count = data[6] >> 4
                if fid in self.last_counter and (self.last_counter[fid]+1) % 16 != count:
                    self.gaps[fid] = self.gaps.get(fid, 0) + 1
                self.last_counter[fid] = count
                if fid == p.IO:
                    self.io_flags = tuple(data[:3])

    def apply_io(self, values, unlock):
        io = self.fresh(p.IO)
        if self.stage != "monitor" or not io or self.io_flags is None:
            raise ValueError("请在监听状态取得有效 I/O 反馈后再发送")
        if io["remote"] or (unlock and (not self.resting() or io["estop"] or io["bumper"] or io["charging"])):
            raise ValueError("请检查遥控接管、停稳及安全停车触发源")
        a,b,ratio = self.io_flags
        current = [a&1,(a>>2)&1,b&1,(b>>2)&3,(b>>4)&1,ratio]
        lights,low,beam,turn,brake,ratio = [old if new is None else new for old,new in zip(current, values)]
        if turn == 3 and not lights:
            turn = 0  # 自动灯控下，双闪仅是反馈状态
        if turn > 2 or ratio > 100:
            raise ValueError("当前反馈含仅反馈可用的值，请明确选择转向灯或触发比例")
        for i,edge in enumerate((1,1,0,0) if unlock else (0,0)):
            if i:
                time.sleep(.020 if unlock else .010)
            count = (self.counters.get(IO_CMD,0)+1)%16
            payload = bytes([lights | edge<<1 | low<<2, beam | turn<<2 | brake<<4,
                             ratio,0,0,0,count<<4])
            data = payload + bytes([p.bcc(payload)])
            self.bus.send(IO_CMD,data)
            self.counters[IO_CMD] = count
            self.record("TX",IO_CMD,data)
        self.reason = "已发安全停车解锁下降沿" if unlock else "已发 I/O 请求，请核对反馈"

    def phase(self, name):
        self.stage = name
        self.entered = time.perf_counter()
        self.stable_since = None
        self.record("STEP", note=name)

    def idle(self, reason):
        self.record("RESULT", note=reason)
        self.reason = reason
        self.pending.clear()
        self.step = self.last_cmd = self.last_tx = None
        self.conflict = False
        self.phase("monitor")

    def begin(self, steps):
        if self.stage != "monitor" or not steps:
            return
        self.record("PLAN", note=" | ".join(step.label() for step in steps))
        self.reason = ""
        self.pending = deque(steps)
        self.phase("起步检查")

    def resting(self):
        return self.stopped() and all(abs(self.fresh(fid).get("speed", float("inf"))) <= p.STOP_MPS
                                      for fid in p.WHEELS)

    def stable(self, condition):
        now = time.perf_counter()
        if not condition:
            self.stable_since = None
        elif self.stable_since is None:
            self.stable_since = now
        return self.stable_since is not None and now-self.stable_since >= .2

    def next_step(self):
        self.step = self.pending.popleft()
        if self.step.require_straight_start and not self.aligned(0):
            raise RuntimeError("步进预转须从四轮 0° ±2° 开始，请先单独回正并核对实际轮角")
        c = self.step.cmd
        self.direction_requested_at = None
        self.direction_confirmed = False
        self.turn_start = 0.0
        self.turn_duration = self.step.preturn_seconds
        if self.step.preturn_rate:
            angles = [self.fresh(fid)[side] for fid in (p.FRONT, p.REAR)
                      for side in ("left", "right")]
            if max(angles)-min(angles) > 2*p.ANGLE_TOL:
                raise RuntimeError("连续对轮起始轮角不一致，请先回正四轮再执行")
            self.turn_start = sum(angles)/len(angles)
            self.turn_duration = abs(c.angle-self.turn_start)/self.step.preturn_rate
        self.phase("零速切档与对轮")

    def crab_angle(self):
        c = self.step.cmd
        return crab_direction(c.speed,c.side)

    def crab_aligned(self):
        # D1D0 由 VCU 选择轮向及滚动正负，+90°/负轮速与 -90°/正轮速等效。
        target = self.crab_angle()
        for fid in (p.FRONT, p.REAR):
            feedback = self.fresh(fid)
            if not feedback:
                return False
            for side in ("left", "right"):
                error = (feedback[side]-target+90) % 180-90
                if abs(error) > p.ANGLE_TOL:
                    return False
        return True

    def aligned_target(self):
        c = self.step.cmd
        fid = p.BODY_FB if c.can_id == p.BODY else p.STEER_FB
        fb = self.fresh(fid)
        # 手册的 D2 控制表将 4T4D 写作 05，反馈表写作 06。
        if not fb or (fb["gear"] != c.gear and not (c.gear == 5 and fb["gear"] == 6)):
            return False
        if c.gear == 5:
            return abs(fb["angle"]-c.angle) <= p.ANGLE_TOL
        if c.gear == 7:
            return self.aligned(c.angle)
        if c.gear == 6:
            return (self.stage == "执行" and c.angle != 0) or self.aligned(0)
        if c.gear == 8 and (c.speed or c.side):
            if self.stage == "零速切档与对轮":
                return True  # 零向量只确认档位，轮向由后续非零 X/Y 请求建立。
            return self.crab_aligned()
        return True

    def release(self):
        self.pending.clear()
        if self.stage != "释放前停稳":
            if self.last_cmd:
                self.step = Step(self.last_cmd.zero(), 0)
                self.phase("释放前停稳")
            else:
                self.idle("已释放控制")

    def tick(self):
        if self.stage == "monitor":
            return
        if time.perf_counter()-self.last_external < .3:
            raise RuntimeError("检测到其他运动指令源")
        self.permit()
        if not all(self.fresh(fid) for fid in (*p.WHEELS, p.FRONT, p.REAR)):
            raise RuntimeError("轮速或实际轮角反馈缺失")
        elapsed = time.perf_counter()-self.entered
        if self.stage == "起步检查":
            if self.stable(self.resting()):
                self.next_step()
            elif elapsed > 3:
                raise RuntimeError("起步时未确认停稳")
            return
        c = self.step.cmd
        if self.stage == "零速切档与对轮":
            target = c.zero()
            duration = self.turn_duration
            if duration:
                angle = self.turn_start + (c.angle-self.turn_start)*min(elapsed/duration, 1.0)
                target = p.wheel(c.gear, 0, angle)
            self.transmit(target)
            if elapsed >= duration + p.FRESH and self.stable(self.aligned_target() and self.resting()):
                self.phase("执行")
            elif elapsed > duration + 3:
                raise RuntimeError("切档或对轮超时，请查看实际轮角")
        elif self.stage == "执行":
            if c.gear == 8 and (c.speed or c.side):
                self.execute_crab(elapsed)
                return
            if not self.aligned_target():
                raise RuntimeError("档位或轮角偏离")
            if elapsed < self.step.seconds:
                self.transmit(self.step.command_at(elapsed))
            else:
                self.transmit(c.zero())
                self.phase("停稳")
        elif self.stage in ("停稳", "释放前停稳"):
            self.transmit(c.zero())
            if self.stable(self.resting()):
                if self.stage == "释放前停稳":
                    self.idle("已停稳并释放控制")
                elif self.step.wait or not self.pending:
                    self.phase("零速保持")
                else:
                    self.next_step()
            elif elapsed > 3:
                raise RuntimeError("停稳超时")
        elif self.stage == "零速保持":
            if not self.resting() or not self.hold_confirmed():
                raise RuntimeError("保持期间档位、轮角或速度偏离")
            self.transmit(c.zero())

    def execute_crab(self, elapsed):
        if self.fresh(p.BODY_FB).get("gear") != 8:
            raise RuntimeError("D1D0 横移档位偏离")
        command = self.step.command_at(elapsed)
        moving = round(command.speed*1000) or round(command.side*1000)
        if moving:
            now = time.perf_counter()
            if self.direction_requested_at is None:
                self.direction_requested_at = now
            aligned = self.crab_aligned()
            if self.direction_confirmed and not aligned:
                raise RuntimeError("横移实际轮角偏离")
            if not self.direction_confirmed:
                if self.stable(aligned):
                    self.direction_confirmed = True
                    self.record("CHECK", note="D1D0 非零速度请求后，四轮方向已确认")
                elif now-self.direction_requested_at > 3:
                    raise RuntimeError("D1D0 已发送非零 X/Y 速度，但四轮方向建立超时")
        self.transmit(command)
        if elapsed >= self.step.seconds:
            if not self.direction_confirmed:
                raise RuntimeError("D1D0 动作结束前未确认四轮方向，请检查反馈")
            self.phase("停稳")

    def hold_confirmed(self):
        c = self.step.cmd
        if c.can_id == p.BODY:
            return self.fresh(p.BODY_FB).get("gear") == c.gear
        return self.aligned_target()


class Session(Qt.QThread):
    view = Qt.pyqtSignal(object)
    error = Qt.pyqtSignal(str)

    def __init__(self, demo, channel):
        super().__init__()
        self.demo, self.channel = demo, channel
        self.requests = Queue()
        self.closing = Event()

    def run(self):
        bus = None
        try:
            bus = DemoBus() if self.demo else p.AdapterCAN("pcan", self.channel)
            folder = Path(__file__).parent / "can_logs"
            folder.mkdir(exist_ok=True)
            path = folder / (datetime.now().strftime("%Y%m%d_%H%M%S_%f")
                             + ("_demo" if self.demo else "_can") + "_console.csv")
            with path.open("x", newline="", encoding="utf-8-sig") as stream:
                writer = csv.writer(stream)
                writer.writerow(("elapsed_s", "step", "dir", "id", "hex", "note"))
                ctl = Controller(bus, self.demo, writer)
                refresh = 0
                while True:
                    try:
                        ctl.receive()
                        if self.closing.is_set():
                            if ctl.stage == "monitor":
                                break
                            ctl.release()
                        else:
                            try:
                                action, steps = self.requests.get_nowait()
                            except Empty:
                                action, steps = "", ()
                            if action == "start":
                                ctl.begin(steps)
                            elif action == "next" and ctl.stage == "零速保持" and ctl.pending:
                                if ctl.hold_confirmed() and ctl.resting():
                                    ctl.next_step()
                            elif action == "release":
                                ctl.release()
                            elif action == "io":
                                try:
                                    ctl.apply_io(*steps)
                                except ValueError as exc:
                                    ctl.reason = str(exc)
                        ctl.tick()
                    except (RuntimeError, OSError) as exc:
                        if ctl.stage == "monitor":
                            raise
                        io = ctl.fresh(p.IO)
                        try:
                            if ctl.last_cmd and not ctl.conflict and io and not io["remote"]:
                                ctl.cleanup()
                        finally:
                            ctl.idle(str(exc))
                    now = time.perf_counter()
                    if now >= refresh:
                        self.view.emit((ctl.stage, ctl.reason, len(ctl.pending), ctl.last_cmd,
                                        {i: ctl.fresh(i) for i in p.IDS}, ctl.io_flags,
                                        dict(ctl.gaps), path.name))
                        refresh = now + .1
                    ctl.pace()
        except Exception as exc:
            self.error.emit(str(exc))
        finally:
            if bus:
                bus.close()


class Console(W.QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("FW-mini-pro · 底盘调试台")
        self.resize(1000, 590)
        self.worker = None
        self.closing = False
        self.steps = []
        layout = W.QVBoxLayout(self)
        bar = W.QHBoxLayout()
        layout.addLayout(bar)
        self.source = W.QComboBox()
        self.source.addItems(["模拟底盘", "实车 PCAN · 500 kbit/s"])
        self.channel = W.QLineEdit("PCAN_USBBUS1")
        self.connect_btn = W.QPushButton("连接监听")
        self.connect_btn.clicked.connect(self.connect_bus)
        for widget in (self.source, self.channel, self.connect_btn):
            bar.addWidget(widget)
        panels = W.QHBoxLayout()
        layout.addLayout(panels)
        left = W.QGroupBox("实时反馈")
        panels.addWidget(left, 1)
        form = W.QFormLayout(left)
        self.readings = {}
        for name in ("车体反馈 D1EF", "虚拟轮反馈 D2EF", "前轮角 L / R", "后轮角 L / R",
                     "轮速 / 累计脉冲", "控制与保护", "低功耗", "灯光与解锁", "反馈心跳", "当前发送", "记录文件"):
            label = W.QLabel("—")
            label.setWordWrap(True)
            form.addRow(name, label)
            self.readings[name] = label
        tabs = W.QTabWidget()
        panels.addWidget(tabs, 1)
        right = W.QWidget()
        tabs.addTab(right,"运动控制与编排")
        edit = W.QVBoxLayout(right)
        self.mode = W.QComboBox()
        self.mode.addItems(["D1D0 · 车体速度控制", "D2D0 · 虚拟轮控制"])
        edit.addWidget(self.mode)
        fields = W.QFormLayout()
        edit.addLayout(fields)
        self.gear = W.QComboBox()
        fields.addRow("目标档位",self.gear)
        self.speed = W.QDoubleSpinBox()
        self.speed.setRange(-.3, .3)
        self.speed.setDecimals(3)
        self.speed.setSingleStep(.01)
        self.speed_label = W.QLabel()
        fields.addRow(self.speed_label, self.speed)
        self.angle = W.QDoubleSpinBox()
        self.angle.setRange(-90,90)
        self.angle.setDecimals(2)
        self.angle_label = W.QLabel()
        fields.addRow(self.angle_label,self.angle)
        self.side = W.QDoubleSpinBox()
        self.side.setDecimals(3)
        self.side.setRange(-.3,.3)
        self.side.setSingleStep(.01)
        fields.addRow("车体 vy (m/s)",self.side)
        self.seconds = W.QDoubleSpinBox()
        self.seconds.setRange(.4, 60)
        self.seconds.setValue(1)
        fields.addRow("执行总时长 (s)", self.seconds)
        self.ramp = W.QDoubleSpinBox()
        self.ramp.setRange(.2,10)
        self.ramp.setSingleStep(.1)
        self.ramp.setValue(1)
        self.ramp.setToolTip("从零到目标速度的时间，正常结束前用相同时间减速。总时长较短时峰值自动降低。")
        fields.addRow("起步 / 减速各用时 (s)",self.ramp)
        self.wait = W.QCheckBox("本步停稳后等待手动放行")
        edit.addWidget(self.wait)
        self.mode.currentIndexChanged.connect(self.mode_changed)
        self.gear.currentIndexChanged.connect(self.gear_changed)
        self.mode_changed(0)
        self.list = W.QListWidget()
        edit.addWidget(self.list)
        buttons = W.QHBoxLayout()
        edit.addLayout(buttons)
        self.single = W.QPushButton("执行当前参数")
        self.single.clicked.connect(self.run_current)
        self.single.setEnabled(False)
        buttons.addWidget(self.single)
        for text, slot in (("加入步骤", self.add), ("删除选中", self.remove)):
            button = W.QPushButton(text)
            button.clicked.connect(slot)
            buttons.addWidget(button)
        presets = W.QPushButton("追加预设")
        menu = W.QMenu(presets)
        menu.addAction("倒行 → 预转 → 左移", self.example)
        menu.addAction("零速连续预转 0° → +90°（0.9 s，每 20 ms 更新）", self.stepped_turn)
        menu.addAction("D2D0 口字：前进 → 右移 → 后退 → 左移（0.3 m/s，各 6 s）", self.square)
        menu.addAction("D2D0 多圈平滑口字（选择圈数）", self.multi_square)
        menu.addAction("D2D0 朴素口字：直接起停与转轮（0.3 m/s，各 6 s）", self.plain_square)
        presets.setMenu(menu)
        buttons.addWidget(presets)
        run = W.QHBoxLayout()
        layout.addLayout(run)
        self.start = W.QPushButton("执行序列")
        self.next = W.QPushButton("下一步")
        self.release = W.QPushButton("停稳并释放控制")
        for btn in (self.start, self.next, self.release):
            run.addWidget(btn)
            btn.setEnabled(False)
        self.start.clicked.connect(self.start_run)
        self.next.clicked.connect(lambda: self.send("next"))
        self.release.clicked.connect(lambda: self.send("release"))
        self.status = W.QLabel("未连接")
        layout.addWidget(self.status)
        io_tab = W.QWidget()
        tabs.addTab(io_tab,"D7D0 · I/O 控制")
        io_form = W.QFormLayout(io_tab)
        self.io_inputs = []
        for name, options in (("灯控制权",["自动","自由控制"]),("低功耗",["禁用","启用"]),
                              ("近光灯",["关","开"]),("转向灯",["全关","左","右"]),
                              ("制动灯",["关","开"])):
            box = W.QComboBox()
            box.addItems(["沿用当前反馈",*options])
            io_form.addRow(name,box)
            self.io_inputs.append(box)
        self.ratio = W.QSpinBox()
        self.ratio.setRange(-1,100)
        self.ratio.setValue(-1)
        self.ratio.setSpecialValueText("沿用当前反馈")
        io_form.addRow("低功耗触发比例 (%)",self.ratio)
        self.io_apply = W.QPushButton("发送 I/O 设置")
        self.unlock = W.QPushButton("安全停车解锁（下降沿）")
        for button in (self.io_apply,self.unlock):
            io_form.addRow(button)
            button.setEnabled(False)
        self.io_apply.clicked.connect(lambda:self.request_io(False))
        self.unlock.clicked.connect(lambda:self.request_io(True))

    def request_io(self,unlock):
        values = [None if w.currentIndex()==0 else w.currentIndex()-1 for w in self.io_inputs]
        values.append(None if self.ratio.value()<0 else self.ratio.value())
        if self.worker:
            self.worker.requests.put(("io",([None]*6 if unlock else values,unlock)))

    def mode_changed(self, index):
        self.gear.blockSignals(True)
        self.gear.clear()
        for gear in ((7,5,1,2,0) if index else (6,8,1,2,0)):
            self.gear.addItem(f"{gear:02d} · {GEARS[gear]}",gear)
        self.gear.blockSignals(False)
        self.gear_changed()
        self.speed_label.setText("虚拟轮速度 (m/s)" if index else "车体 vx (m/s)")
        self.angle_label.setText("虚拟轮角度 (°)" if index else "偏航角速度 ωz (°/s)")
        self.angle.setRange(-90 if index else -30,90 if index else 30)
        self.angle.setValue(0)

    def gear_changed(self):
        gear = self.gear.currentData()
        self.speed.setEnabled(gear in (5,6,7,8))
        self.side.setEnabled(gear == 8)
        self.angle.setEnabled(gear in (5,6,7))
        self.ramp.setEnabled(gear in (5,6,7,8))

    def current_step(self):
        gear = self.gear.currentData()
        speed = self.speed.value() if self.speed.isEnabled() else 0
        angle = self.angle.value() if self.angle.isEnabled() else 0
        side = self.side.value() if self.side.isEnabled() else 0
        if gear == 8 and math.hypot(speed,side) > .3000001:
            W.QMessageBox.information(self,"08 档","当前台架合速度上限为 0.300 m/s")
            return
        c = p.wheel(gear,speed,angle) if self.mode.currentIndex() else p.body(gear,speed,angle,side)
        return Step(c,self.seconds.value(),self.wait.isChecked(),ramp_seconds=self.ramp.value())

    def add(self):
        step = self.current_step()
        if step:
            self.append(step)

    def run_current(self):
        step = self.current_step()
        if self.worker and step:
            self.single.setEnabled(False)
            self.worker.requests.put(("start",(step,)))

    def append(self, step):
        self.steps.append(step)
        self.list.addItem(step.label())

    def remove(self):
        i = self.list.currentRow()
        if i >= 0:
            self.steps.pop(i)
            self.list.takeItem(i)

    def example(self):
        for step in (Step(p.body(6,-.1),5,ramp_seconds=self.ramp.value()), Step(p.wheel(7,0,90),.4,True),
                     Step(p.wheel(7,.1,90),3,ramp_seconds=self.ramp.value())):
            self.append(step)

    def stepped_turn(self):
        self.append(Step(p.wheel(7, 0, 90), .4, require_straight_start=True,
                         preturn_seconds=0.9))

    def square(self):
        self.append_smooth_squares(1)

    def multi_square(self):
        laps, accepted = W.QInputDialog.getInt(self, "多圈平滑口字", "连续圈数", 3, 1, 100)
        if accepted:
            self.append_smooth_squares(laps)

    def append_smooth_squares(self, laps):
        # 驻车时四轮呈交叉角度，先零速请求 07/0° 并确认四轮回正。
        self.append(Step(p.wheel(7, 0, 0), .4))
        # 07 档四轮同向，负轮角朝右；最后沿 -90° 反向滚动完成左移。
        for lap in range(laps):
            for name, speed, angle in (("前进", .3, 0), ("右移", .3, -90),
                                       ("后退", -.3, 0), ("左移", -.3, -90)):
                step = Step(p.wheel(7, speed, angle), 6,
                            ramp_seconds=self.ramp.value(), preturn_rate=100)
                self.append(step)
                self.list.item(self.list.count()-1).setText(
                    f"第 {lap+1}/{laps} 圈 · {name} · {step.label()}")

    def plain_square(self):
        self.append(Step(p.wheel(7, 0, 0), .4, ramp_seconds=0))
        for speed, angle in ((.3, 0), (.3, -90), (-.3, 0), (-.3, -90)):
            self.append(Step(p.wheel(7, speed, angle), 6, ramp_seconds=0))

    def send(self, action):
        if self.worker:
            self.worker.requests.put((action, tuple(self.steps)))

    def start_run(self):
        self.start.setEnabled(False)
        self.send("start")

    def connect_bus(self):
        if self.worker:
            self.worker.closing.set()
            self.connect_btn.setEnabled(False)
            return
        self.worker = Session(self.source.currentIndex()==0, self.channel.text().strip())
        self.source.setEnabled(False)
        self.channel.setEnabled(False)
        self.worker.view.connect(self.render)
        self.worker.error.connect(lambda msg: self.status.setText("连接或运行失败 · "+msg))
        self.worker.finished.connect(self.disconnected)
        self.connect_btn.setText("断开连接")
        self.status.setText("连接中")
        self.worker.start()

    def disconnected(self):
        self.worker.deleteLater()
        self.worker = None
        for label in self.readings.values():
            label.setText("—")
        if not self.status.text().startswith("连接或运行失败"):
            self.status.setText("已断开")
        for btn in (self.start,self.next,self.release,self.io_apply,self.unlock,self.single):
            btn.setEnabled(False)
        for widget in (self.connect_btn,self.source,self.channel,self.list.parentWidget()):
            widget.setEnabled(True)
        self.connect_btn.setText("连接监听")
        if self.closing:
            self.close()

    def render(self, snapshot):
        stage, reason, remaining, cmd, fb, flags, gaps, log = snapshot
        def show(name, fid, fmt):
            self.readings[name].setText(fmt.format(**fb[fid]) if fb[fid] else "无新鲜反馈")
        show("车体反馈 D1EF",p.BODY_FB,"档 {gear:02} · vx {vx:.3f} / vy {vy:.3f} m/s · ωz {wz:.2f} °/s")
        show("虚拟轮反馈 D2EF",p.STEER_FB,"档 {gear:02} · {speed:.3f} m/s · {angle:.2f}°")
        for name,fid in (("前轮角 L / R",p.FRONT),("后轮角 L / R",p.REAR)):
            show(name,fid,"{left:+.2f}° / {right:+.2f}°")
        self.readings["轮速 / 累计脉冲"].setText("\n".join(
            name+"   "+("{speed:+.3f} m/s   {pulses}".format(**fb[fid]) if fb[fid] else "—")
            for fid,name in p.WHEELS.items()))
        show("控制与保护",p.IO,"遥控 {remote} · 急停 {estop} · 防撞 {bumper} · 充电 {charging}")
        io_ok = bool(flags and fb[p.IO])
        if io_ok:
            a,b,ratio = flags
            self.readings["低功耗"].setText(f"启用 {(a>>2)&1} · 触发 {(a>>3)&1} · 比例 {ratio}%")
            self.readings["灯光与解锁"].setText(f"{'自由' if a&1 else '自动'} · 近光 {b&1} · 转向 {('关','左','右','双闪')[(b>>2)&3]} · 制动 {(b>>4)&1} · 解锁 {(a>>1)&1}")
        else:
            for key in ("低功耗","灯光与解锁"):
                self.readings[key].setText("—")
        show("反馈心跳",p.BODY_FB,"车体计数 {counter} · 累计计数跳变 "+str(gaps.get(p.BODY_FB,0)))
        self.readings["当前发送"].setText(command_label(cmd) if cmd else "无周期运动指令")
        self.readings["记录文件"].setText(log)
        idle = stage == "monitor"
        self.single.setEnabled(idle)
        self.io_apply.setEnabled(idle and io_ok)
        self.unlock.setEnabled(idle and io_ok)
        self.status.setText(("只读监听" if idle else stage) + (" · "+reason if reason else ""))
        self.list.parentWidget().setEnabled(idle)
        self.start.setEnabled(idle and bool(self.steps))
        self.next.setEnabled(stage == "零速保持" and remaining > 0)
        self.release.setEnabled(not idle)

    def closeEvent(self, event):
        if self.worker:
            self.closing = True
            self.worker.closing.set()
            event.ignore()
        else:
            event.accept()


if __name__ == "__main__":
    app = W.QApplication(sys.argv)
    app.setStyle("Fusion")
    window = Console()
    window.show()
    sys.exit(app.exec_())
