"""Operator view of the vehicle's two independent telemetry streams."""
import time
from PyQt5 import QtCore as C, QtWidgets as W

DASH = "—"
GEARS = {0:"禁用",1:"驻车",2:"空挡",5:"四驱四转",6:"四驱四转",7:"横移",8:"横移"}
FIX = {0:"无定位",1:"单点定位",2:"差分定位",3:"PPS定位",
       4:"RTK固定解",5:"RTK浮点解",6:"推算",7:"手动定位",8:"模拟定位"}
INS = {0:"初始化",1:"卫导/纯GNSS",2:"组合导航",3:"纯惯导"}
GNSS = {0:"不定位不定向",1:"单点定位定向",2:"伪距差分",3:"组合推算",
        4:"RTK固定解",5:"RTK浮点解",6:"单点定位不定向",7:"伪距差分不定向",
        8:"RTK固定解不定向",9:"RTK浮点解不定向"}
PROTECTIONS = (
    ("cell_overvoltage_protection","单体过压"),
    ("cell_undervoltage_protection","单体欠压"),
    ("pack_overvoltage_protection","整组过压"),
    ("pack_undervoltage_protection","整组欠压"),
    ("charge_overtemp_protection","充电过温"),
    ("charge_lowtemp_protection","充电低温"),
    ("discharge_overtemp_protection","放电过温"),
    ("discharge_lowtemp_protection","放电低温"),
    ("charge_overcurrent_protection","充电过流"),
    ("discharge_overcurrent_protection","放电过流"),
    ("short_circuit_protection","短路"),
    ("front_ic_error","前端IC错误"),
    ("software_mos_lock","MOS锁定"),
)


def fix_tone(text):
    if not text or text == DASH:
        return ""
    if "固定解" in text and "不定向" not in text:
        return "good"
    if any(x in text for x in ("浮点", "单点", "差分", "推算", "不定向")):
        return "warn"
    return ""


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
            ("急停开关","estop"),("防撞条","bumper"),("充电接入","charging"),("车体反馈龄期","age")])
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
        self.section("电池 / BMS", [
            ("电池电压","batt_voltage"),("SOC 电量","batt_soc"),
            ("电池电流","batt_current"),("剩余容量","batt_remaining"),
            ("最高温度","batt_tmax"),("最低温度","batt_tmin"),
            ("BMS 充电","batt_charging"),("BMS 加热","batt_heating"),
            ("保护状态","batt_protect"),("BMS 龄期","batt_age"),
            ("故障信息","fault_state"),("故障寄存器","fault_detail")])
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

        batt = fresh(d,"battery")
        flags = fresh(d,"battery_flags")
        fault = fresh(d,"fault")
        self.put("batt_voltage",fmt(batt.get("voltage_v"),2," V"))
        self.put("batt_current",fmt(batt.get("current_a"),2," A"))
        self.put("batt_remaining",fmt(batt.get("remaining_ah"),2," Ah"))
        soc = flags.get("soc_percent")
        self.put("batt_soc",DASH if soc is None else f"{soc}%",
                 "warn" if soc is not None and soc < 20 else "good" if soc is not None else "")
        self.put("batt_tmax",fmt(flags.get("max_temp_c"),1," ℃"))
        self.put("batt_tmin",fmt(flags.get("min_temp_c"),1," ℃"))
        charging = flags.get("charging")
        self.put("batt_charging",DASH if charging is None else "充电中" if charging else "未充电",
                 "warn" if charging else "")
        heating = flags.get("heating")
        self.put("batt_heating",DASH if heating is None else "加热中" if heating else "未加热",
                 "warn" if heating else "")
        if flags:
            active = [name for key,name in PROTECTIONS if flags.get(key)]
            if active:
                text = " / ".join(active[:2]) + (f" +{len(active)-2}" if len(active) > 2 else "")
                self.put("batt_protect",text,"alarm")
                self.cells["batt_protect"].setToolTip("触发: " + " / ".join(active))
            else:
                self.put("batt_protect","正常","good")
                self.cells["batt_protect"].setToolTip("所有保护标志为关闭")
        else:
            self.put("batt_protect",DASH)
        ages = [d.get(k,{}).get("age_ms") for k in ("battery","battery_flags")
                if fresh(d,k) and d.get(k,{}).get("age_ms") is not None]
        self.put("batt_age",fmt(max(ages) if ages else None,0," ms"),
                 "warn" if not batt or not flags else "")
        if batt.get("hex"):
            self.cells["batt_voltage"].setToolTip("原始帧 " + str(batt.get("hex")))
        if flags.get("hex"):
            self.cells["batt_soc"].setToolTip("原始帧 " + str(flags.get("hex")))
        if fault:
            level = fault.get("level")
            if level == 0:
                self.put("fault_state","无故障","good")
            else:
                self.put("fault_state",
                         f"等级 {int(level or 0):02X} · 部件 {int(fault.get('component') or 0):02X} · 码 {int(fault.get('code') or 0):02X}",
                         "alarm")
            cid = fault.get("component_id")
            reg = fault.get("register")
            self.put("fault_detail",
                     DASH if cid is None and reg is None else
                     f"ID {int(cid or 0):02X} · REG {int(reg or 0):04X}")
        else:
            self.put("fault_state",DASH)
            self.put("fault_detail",DASH)


class Navigation(Panel):
    def __init__(self):
        super().__init__("SV200  /  组合导航", [
            ("fix","定位解"),("mode","导航模式"),("yaw","航向角 °")])
        self.section("定位与解算", [
            ("定位来源","source"),("GNSS 解类型","gnss_fix"),("主天线卫星数","sats"),
            ("副天线卫星数","sats2"),("纬度","lat"),("经度","lon"),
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
        navx = fresh(d,"inspvaxa")
        nav = min((x for x in (binary,navx) if x),
                  key=lambda x:x.get("age_ms",0),default={})
        gga,rmc = fresh(d,"gga"),fresh(d,"rmc")
        nav_valid = bool(nav) and (nav.get("has_nav") is True or nav.get("ins_mode") in (1,2,3))
        ins_raw = nav.get("ins_mode")
        ins_text = nav.get("ins_mode_text")
        if not ins_text and ins_raw is not None:
            ins_text = mode(INS,ins_raw)
        gnss_raw = nav.get("gnss_mode")
        gnss_text = nav.get("gnss_mode_text")
        if not gnss_text and gnss_raw is not None:
            gnss_text = mode(GNSS,gnss_raw)
        gga_code = gga.get("quality")
        gga_text = gga.get("quality_text") if gga_code is not None else None
        if not gga_text and gga_code is not None:
            gga_text = mode(FIX,gga_code)
        self.put("mode",ins_text or DASH,
                 "good" if ins_text=="组合导航" else "warn" if ins_text in ("初始化","纯惯导") else "")
        self.cells["mode"].setToolTip("原始状态码 " + str(ins_raw if ins_raw is not None else DASH))
        if nav and gnss_text is not None and (nav_valid or gnss_raw not in (None,0)
                                              or nav.get("status") not in (None,0)):
            fix = gnss_text
        elif gga_code not in (None,0) and gga_text:
            fix = gga_text
        elif gnss_text is not None:
            fix = gnss_text
        elif gga_text is not None:
            fix = gga_text
        else:
            fix = None
        self.put("fix",fix or DASH,fix_tone(fix))
        self.put("gnss_fix",gnss_text or gga_text or DASH,fix_tone(gnss_text or gga_text))
        self.cells["fix"].setToolTip(
            f"导航状态 gnss_mode={gnss_raw if gnss_raw is not None else DASH}"
            f" · GGA quality={gga_code if gga_code is not None else DASH}")
        self.put("source","INSPVATZCB" if binary else "INSPVAXA" if navx else
                 "GGA" if gga else "RMC" if rmc else DASH)
        sats = nav.get("ns") if nav.get("ns") is not None else gga.get("satellites")
        self.put("sats",sats)
        self.cells["sats"].setToolTip(
            f"INS ns={nav.get('ns',DASH)} · GGA satellites={gga.get('satellites',DASH)}")
        self.put("sats2",nav.get("ns2"))
        pos_gga = gga if gga_code not in (None,0) and (
            gga.get("lat") is not None or gga.get("lon") is not None) else {}
        pos_rmc = rmc if rmc.get("status")=="A" and (
            rmc.get("lat") is not None or rmc.get("lon") is not None) else {}
        pos_nav = nav if nav_valid and (
            nav.get("lat") is not None or nav.get("lon") is not None) else {}
        pos = pos_gga or pos_rmc or pos_nav
        self.put("lat",fmt(pos.get("lat"),8,"°"))
        self.put("lon",fmt(pos.get("lon"),8,"°"))
        alt = pos_gga.get("altitude_m")
        if alt is None and pos_nav:
            alt = pos_nav.get("alt_m")
        elif alt is None and rmc.get("status")=="A":
            alt = nav.get("alt_m") if nav_valid else None
        self.put("alt",fmt(alt,3," m"))
        self.cells["alt"].setToolTip("海拔高度" if pos_gga else "导航解高度")
        hdop = gga.get("hdop") if pos_gga else nav.get("hdop")
        if hdop is None:
            hdop = gga.get("hdop")
        self.put("hdop",fmt(hdop))
        age = gga.get("age_s") if gga.get("age_s") is not None else nav.get("age_s")
        self.put("age",fmt(age,1," s"))
        self.put("nav_age",fmt(nav.get("age_ms"),0," ms"))
        for k in ("roll","pitch","yaw","ve","vn","vu"):
            speed = k.startswith("v")
            self.put(k,fmt(nav.get(k) if nav_valid else None,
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
