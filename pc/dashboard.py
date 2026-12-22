"""Operator view of the vehicle's two independent telemetry streams."""
import time
from PyQt5 import QtCore as C, QtWidgets as W

DASH = "—"
GEARS = {0:"禁用",1:"驻车",2:"空挡",5:"四驱四转",6:"四驱四转",7:"横移",8:"横移"}
FIX = {0:"无定位",1:"单点定位",2:"差分定位",4:"RTK 固定",5:"RTK 浮点",6:"推算"}
INS = {0:"初始化",1:"卫导",2:"组合导航",3:"纯惯导"}
GNSS = {0:"无定位",1:"单点定位",2:"差分定位",3:"组合推算",4:"RTK 固定",5:"RTK 浮点",
        6:"单点定位",7:"差分定位",8:"RTK 固定",9:"RTK 浮点"}


def fmt(value, digits=2, unit=""):
    return DASH if value is None else f"{value:.{digits}f}{unit}"


def mode(mapping, value):
    return DASH if value is None else mapping.get(value, f"代码 {value}")


def fresh(data, key):
    item = data.get(key) or {}
    return item if item.get("valid") else {}


def label(text, role="plain", center=False):
    w = W.QLabel(text)
    w.setTextFormat(C.Qt.PlainText)
    w.setObjectName(role)
    if center:
        w.setAlignment(C.Qt.AlignCenter)
    return w


class Panel(W.QFrame):
    def __init__(self, title, metrics):
        super().__init__()
        self.setObjectName("panel")
        self.cells = {}
        self.box = W.QVBoxLayout(self)
        self.box.setContentsMargins(16,12,16,12)
        self.box.setSpacing(4)
        top = W.QHBoxLayout()
        top.addWidget(label(title,"title"))
        top.addStretch()
        top.addWidget(self.cell("state","state"))
        self.box.addLayout(top)
        line = W.QHBoxLayout()
        for key, text in metrics:
            block = W.QFrame()
            block.setObjectName("metric")
            layout = W.QVBoxLayout(block)
            layout.setContentsMargins(4,8,4,8)
            layout.addWidget(label(text,"caption",True))
            layout.addWidget(self.cell(key,"number",True))
            line.addWidget(block,1)
        self.box.addLayout(line)

    def cell(self, key, role="value", center=False):
        self.cells[key] = label(DASH,role,center)
        return self.cells[key]

    def section(self, title, pairs):
        self.box.addWidget(label(title,"section"))
        grid = W.QGridLayout()
        grid.setVerticalSpacing(4)
        grid.setHorizontalSpacing(10)
        for i,(name,key) in enumerate(pairs):
            r,c = i//2, (i%2)*2
            grid.addWidget(label(name,"caption"),r,c)
            grid.addWidget(self.cell(key),r,c+1)
            grid.setColumnStretch(c+1,1)
        self.box.addLayout(grid,grid.rowCount())

    def put(self, key, text, tone=""):
        w = self.cells[key]
        w.setText(str(text) if text is not None else DASH)
        if w.property("tone") != tone:
            w.setProperty("tone",tone)
            w.style().unpolish(w)
            w.style().polish(w)

    def clear(self, reason):
        for key in self.cells:
            self.put(key,DASH)
            self.cells[key].setToolTip("")
        self.put("state",reason,"muted")
        self.cells["state"].setToolTip("")

    def health(self, data):
        error = data.get("error")
        ok = data.get("valid")
        state = ("接口异常" if error else "反馈有效" if ok else
                 "未配置" if not data.get("channel") else "等待有效反馈")
        self.put("state", (data.get("channel") or "")+"  ·  "+state if data.get("channel")
                 else state, "good" if ok and not error else "warn")
        self.cells["state"].setToolTip(error or "")
        for key in ("rx","invalid"):
            self.put(key, data.get(key),"warn" if key=="invalid" and data.get(key) else "")


class Chassis(Panel):
    def __init__(self):
        super().__init__("底盘  /  FW-mini-pro", [
            ("gear","实际档位"), ("vx","纵向速度  m/s"), ("vy","横向速度  m/s")])
        self.section("运动与控制", [
            ("偏航角速度","wz"),("实体遥控","remote"),("虚拟轮角","angle"),("虚拟轮速","speed"),
            ("急停开关","estop"),("防撞条","bumper"),("充电状态","charging"),("车体反馈龄期","age")])
        self.box.addWidget(label("四轮反馈","section"))
        grid = W.QGridLayout()
        grid.setSpacing(4)
        for i,name in enumerate(("车轮","转角 °","轮速 m/s","编码器脉冲","轮速龄期 ms")):
            grid.addWidget(label(name,"caption",True),0,i)
            grid.setColumnStretch(i,1)
        for i,(key,name) in enumerate(zip(("LF","RF","LR","RR"),("左前","右前","左后","右后")),1):
            grid.addWidget(label(name,"plain",True),i,0)
            for j,suffix in enumerate(("angle","speed","pulses","age"),1):
                grid.addWidget(self.cell(key+suffix,"value",True),i,j)
        self.box.addLayout(grid,5)
        self.section("总线诊断", [("接收帧数","rx"),("无效帧数","invalid")])

    def display(self, d):
        self.health(d)
        b,io,st = (fresh(d,k) for k in ("body","io","steer"))
        self.put("gear",mode(GEARS,b.get("gear")))
        self.cells["gear"].setToolTip("原始档位 " + str(b.get("gear",DASH)))
        self.put("vx",fmt(b.get("vx_mps"),3))
        self.put("vy",fmt(b.get("vy_mps"),3))
        self.put("wz",fmt(b.get("wz_dps"),2," °/s"))
        self.put("age",fmt(d.get("body",{}).get("age_ms"),0," ms"))
        self.put("angle",fmt(st.get("angle_deg"),2,"°"))
        self.put("speed",fmt(st.get("speed_mps"),3," m/s"))
        for k,on,off in [("remote","已接管","未接管"),("estop","已触发","未触发"),
                         ("bumper","已触发","未触发"),("charging","有效","未激活")]:
            v = io.get(k)
            self.put(k,DASH if v is None else on if v else off,
                     "alarm" if v and k in ("estop","bumper") else "warn" if v else "")
            self.cells[k].setToolTip("原始值 " + str(v))
        for wheel in ("LF","RF","LR","RR"):
            axle = fresh(d,"front" if wheel[1]=="F" else "rear")
            w = fresh(d,wheel)
            self.put(wheel+"angle",fmt(axle.get("left_deg" if wheel[0]=="L" else "right_deg")))
            self.put(wheel+"speed",fmt(w.get("speed_mps"),3))
            self.put(wheel+"pulses",w.get("pulses"))
            self.put(wheel+"age",fmt(d.get(wheel,{}).get("age_ms"),0),"warn" if not w else "")


class Navigation(Panel):
    def __init__(self):
        super().__init__("SV200  /  组合导航", [
            ("fix","定位解"),("sats","主天线卫星数"),("yaw","航向角 °")])
        self.section("定位与解算", [
            ("定位来源","source"),("惯导状态","mode"),("纬度","lat"),("经度","lon"),
            ("高度","alt"),("水平精度因子","hdop"),("差分龄期","age"),("导航龄期","nav_age")])
        self.section("姿态与速度", [
            ("横滚角","roll"),("俯仰角","pitch"),("东向速度","ve"),("北向速度","vn"),
            ("天向速度","vu"),("航迹角","course")])
        self.box.addWidget(label("设备原始读数  ·  X / Y / Z","section"))
        axes = W.QGridLayout()
        for row,(key,name) in enumerate((("gyro","角速率"),("acc","加速度"))):
            axes.addWidget(label(name,"caption"),row,0)
            for col,axis in enumerate("xyz",1):
                axes.addWidget(self.cell(key+"_"+axis,"value",True),row,col)
                axes.setColumnStretch(col,1)
        self.box.addLayout(axes,2)
        self.section("总线诊断", [("接收帧数","rx"),("无效帧数","invalid")])

    def display(self,d):
        self.health(d)
        binary = fresh(d,"ins")
        nav = min((x for x in (binary,fresh(d,"inspvaxa")) if x),
                  key=lambda x:x.get("age_ms",0),default={})
        gga,rmc = fresh(d,"gga"),fresh(d,"rmc")
        pos = gga or nav
        code = gga.get("quality") if gga else nav.get("gnss_mode")
        fix = mode(FIX if gga else GNSS,code)
        self.put("fix",fix,"good" if fix=="RTK 固定" else "warn" if code==0 else "")
        self.put("source","GGA" if gga else nav.get("type",DASH))
        self.put("mode",mode(INS,nav.get("ins_mode")))
        self.put("sats",gga.get("satellites") if gga else nav.get("ns"))
        self.put("hdop",fmt(pos.get("hdop")))
        self.put("age",fmt(pos.get("age_s"),1," s"))
        self.put("nav_age",fmt(nav.get("age_ms"),0," ms"))
        for k in ("lat","lon"):
            self.put(k,fmt(pos.get(k) if code else None,8,"°"))
        self.put("alt",fmt(pos.get("altitude_m" if gga else "alt_m") if code else None,3," m"))
        self.cells["alt"].setToolTip("海拔高度" if gga else "导航解高度")
        for k in ("roll","pitch","yaw","ve","vn","vu"):
            speed = k.startswith("v")
            self.put(k,fmt(nav.get(k) if nav.get("ins_mode") in (1,2,3) else None,
                           3 if speed else 2," m/s" if speed else "" if k=="yaw" else "°"))
        self.put("course",fmt(rmc.get("course_deg") if rmc.get("status")=="A" else None,2,"°"))
        for k in ("gyro","acc"):
            for axis in "xyz":
                key = k+"_"+axis
                self.put(key,fmt(binary.get(key),3))


class Dashboard(W.QScrollArea):
    def __init__(self):
        super().__init__()
        self.setWidgetResizable(True)
        self.setFrameShape(W.QFrame.NoFrame)
        body = W.QWidget()
        self.grid = W.QGridLayout(body)
        self.grid.setContentsMargins(0,8,0,0)
        self.grid.setSpacing(12)
        self.panels = {"chassis.state":Chassis(), "sv200.state":Navigation()}
        self.stacked = None
        self.setWidget(body)
        self.reset()

    def resizeEvent(self,event):
        super().resizeEvent(event)
        stacked = self.viewport().width() < max(1100, self.fontMetrics().height()*57)
        if stacked != self.stacked:
            self.stacked = stacked
            for i,p in enumerate(self.panels.values()):
                self.grid.removeWidget(p)
                self.grid.addWidget(p,i if stacked else 0,0 if stacked else i)
            self.grid.setColumnStretch(0,1)
            self.grid.setColumnStretch(1,0 if stacked else 1)

    def reset(self, active=()):
        self.seen = {}
        for topic,p in self.panels.items():
            p.clear("等待数据" if topic in active else "未订阅")

    def sample(self, topic, data):
        if topic in self.panels:
            self.seen[topic] = time.monotonic()
            self.panels[topic].display(data)

    def expire(self):
        for name,stamp in list(self.seen.items()):
            if time.monotonic()-stamp > 2.5:
                self.panels[name].clear("数据超时")
                del self.seen[name]
