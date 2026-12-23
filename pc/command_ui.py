"""Command discovery, response formatting and timed step editor."""
import json
import time
from PyQt5 import QtCore as C, QtGui as G, QtWidgets as W
from dashboard import GEARS, FIX, GNSS, INS, mode, label

GROUPS = {"chassis":"底盘", "sv200":"SV200 导航", "system":"系统", "demo":"模拟调试", "device":"预留设备"}
PHASES = dict(idle="空闲", action_prepare="准备中", action_run="执行中",
              action_stopping="停车中", job_unlock="解锁中", job_park="驻车中",
              job_pre_steer="预转向中", job_raw="原始帧发送中")
FIELDS = dict(state="控制阶段", enabled="底盘发送", raw_enabled="原始帧发送", feedback_ok="反馈有效",
    safe="安全条件满足", stopped="已停稳", remote="遥控接管", estop="急停触发", bumper="防撞信号",
    charging="充电信号", reason="原因", action="当前动作", action_id="动作编号", job="当前任务",
    action_done="动作结束", action_reason="结束原因", lease_ms="控制权剩余 (ms)", tx="发送统计",
    frames="帧数", errors="错误数", last_gap_ms="最近间隔 (ms)", max_gap_ms="最大间隔 (ms)",
    target="控制目标", output="最近输出", last_job="上次任务", counters="计数器", gear="档位",
    body="车体", steer="虚拟轮", front="前轴", rear="后轴", io="输入输出", LF="左前轮", RF="右前轮",
    LR="左后轮", RR="右后轮", vx_mps="纵向速度 (m/s)", vy_mps="横向速度 (m/s)", wz_dps="角速度 (°/s)",
    speed_mps="速度 (m/s)", angle_deg="转角 (°)", left_deg="左轮角 (°)", right_deg="右轮角 (°)",
    age_ms="数据龄期 (ms)", pulses="编码器脉冲", channel="通道", bound="已绑定", valid="数据有效",
    rx="接收帧数", invalid="无效帧数", error="错误", hex="原始数据", counter="计数", ins="惯导",
    lat="纬度 (°)", lon="经度 (°)", alt_m="高度 (m)", altitude_m="海拔 (m)", roll="横滚 (°)",
    pitch="俯仰 (°)", yaw="航向 (°)", ns="主天线卫星数", ns2="副天线卫星数", satellites="卫星数",
    quality="GGA 定位质量", quality_text="GGA 定位说明", gnss_mode="GNSS 解代码",
    gnss_mode_text="GNSS 解类型", ins_mode="导航模式代码", ins_mode_text="导航模式",
    has_nav="导航有效", status="状态码", status_text="状态说明", age_s="差分龄期 (s)",
    host="主机", arch="架构", version="版本", can_tx="CAN 发送", uptime_ms="运行时间 (ms)",
    value="数值", text="文本", step="步骤", refresh_ms="续期间隔 (ms)", event="事件",
    accepted="已受理", mode="模式", profile="配置", distance="距离 (m)",
    chassis_valid="底盘有效", sv200_valid="导航有效", chassis_control="控制阶段",
    battery="电池", battery_flags="电池标志", voltage_v="电池电压 (V)", current_a="电池电流 (A)",
    remaining_ah="剩余容量 (Ah)", soc_percent="SOC 电量 (%)", max_temp_c="最高温度 (℃)",
    min_temp_c="最低温度 (℃)", heating="加热中", cell_overvoltage_protection="单体过压保护",
    cell_undervoltage_protection="单体欠压保护", pack_overvoltage_protection="整组过压保护",
    pack_undervoltage_protection="整组欠压保护", charge_overtemp_protection="充电过温保护",
    charge_lowtemp_protection="充电低温保护", discharge_overtemp_protection="放电过温保护",
    discharge_lowtemp_protection="放电低温保护", charge_overcurrent_protection="充电过流保护",
    discharge_overcurrent_protection="放电过流保护", short_circuit_protection="短路保护",
    front_ic_error="前端 IC 错误", software_mos_lock="MOS 软件锁定",
    drive_motor_current="驱动电机电流", steer_motor_current="转向电机电流", fault="故障",
    level="故障等级", component="故障部件", component_id="故障部件 ID", code="故障码",
    register="故障寄存器", left_front_a="左前电流 (A)", left_rear_a="左后电流 (A)",
    right_front_a="右前电流 (A)", right_rear_a="右后电流 (A)",
    left_front_stall="左前堵转", left_rear_stall="左后堵转", right_front_stall="右前堵转",
    right_rear_stall="右后堵转")
REASONS = dict(not_connected="设备未连接", BUSY="控制权被占用", INVALID_STEP="步骤不受支持",
    NO_CONTROL="无控制权", INVALID_PARAM="参数无效", STALE_FEEDBACK="反馈过期",
    stopped="已停止", released="已释放", completed="已完成", timeout="超时")


def readable(key, v):
    if v is None or v == "":
        return "—"
    if isinstance(v, bool):
        return "是" if v else "否"
    if key in ("state","chassis_control"):
        return PHASES.get(v,str(v))
    if key in ("reason","action_reason","error"):
        return REASONS.get(str(v),str(v))
    if isinstance(v,int) and key in ("gear","quality","ins_mode","gnss_mode"):
        return mode(dict(gear=GEARS,quality=FIX,ins_mode=INS,gnss_mode=GNSS)[key],v)
    if isinstance(v,list):
        return json.dumps(v,ensure_ascii=False)
    return {"4t4d":"四驱四转","crab":"横移"}.get(str(v),str(v)) if key=="gear" else str(v)


class Catalog(W.QTreeWidget):
    def __init__(self):
        super().__init__()
        self.setHeaderHidden(True)
        self.setRootIsDecorated(False)
        self.setIndentation(12)
        self.setColumnCount(2)
        self.header().setStretchLastSection(False)
        self.header().setSectionResizeMode(0,W.QHeaderView.Stretch)
        self.header().setSectionResizeMode(1,W.QHeaderView.ResizeToContents)
        self.clear()

    def clear(self):
        self.items_by_index = []
        self.groups = {}
        super().clear()

    def populate(self,specs):
        self.clear()
        for name,s in specs.items():
            if name=="parameter.set" or name.startswith("system.list_"):
                continue
            group = s.get("group") or name.split(".")[0]
            if group not in self.groups:
                head = W.QTreeWidgetItem(self,[GROUPS.get(group,group)])
                head.setFlags(C.Qt.ItemIsEnabled)
                head.setFirstColumnSpanned(True)
                head.setBackground(0,G.QColor("#e7eff7"))
                head.setForeground(0,G.QColor("#125985"))
                self.groups[group] = head
            tag = "停用" if not s.get("available") else "控制" if s.get("requires_control") else ""
            item = W.QTreeWidgetItem(self.groups[group],[s["title"],tag])
            item.setData(0,C.Qt.UserRole,s)
            item.setToolTip(0,name+"  "+(s.get("reason") or ""))
            item.setForeground(1,G.QColor("#a65606" if tag=="停用" else "#196f89"))
            self.items_by_index.append(item)
        self.expandAll()
        if self.items_by_index:
            self.setCurrentIndex(next((i for i in range(self.count())
                                      if self.itemData(i)["name"]=="chassis.get_control"),0))

    def filter_items(self,text):
        for group in self.groups.values():
            shown = False
            for j in range(group.childCount()):
                item = group.child(j)
                match = text.strip().lower() in (group.text(0)+item.text(0)+item.data(0,C.Qt.UserRole)["name"]).lower()
                item.setHidden(not match)
                shown |= match
            group.setHidden(not shown)
            group.setExpanded(True)
        if not self.currentItem() or self.currentItem().isHidden():
            self.setCurrentItem(next((i for i in self.items_by_index if not i.isHidden()),None))

    def count(self):
        return len(self.items_by_index)

    def itemData(self,i):
        return self.items_by_index[i].data(0,C.Qt.UserRole)

    def currentData(self):
        return self.currentItem().data(0,C.Qt.UserRole) if self.currentItem() else None

    def setCurrentIndex(self,i):
        if isinstance(i,int):
            self.setCurrentItem(self.items_by_index[i])
        else:
            super().setCurrentIndex(i)


def btn(title,slot):
    b = W.QPushButton(title)
    b.clicked.connect(slot)
    return b


def line(layout,*items):
    row = W.QHBoxLayout()
    for w in items:
        if w is None:
            row.addStretch()
        else:
            row.addWidget(w)
    layout.addLayout(row)


class CommandUI:
    def command_page(self):
        page = W.QSplitter()
        page.setChildrenCollapsible(False)
        left = W.QFrame()
        left.setObjectName("panel")
        layout = W.QVBoxLayout(left)
        self.discover_btn = btn("重新发现",self.discover)
        line(layout,label("指令库","title"),None,self.discover_btn)
        self.search = W.QLineEdit()
        self.search.setPlaceholderText("搜索名称或指令 ID")
        self.search.setClearButtonEnabled(True)
        layout.addWidget(self.search)
        self.commands = Catalog()
        self.search.textChanged.connect(self.commands.filter_items)
        self.commands.currentItemChanged.connect(self.build_form)
        layout.addWidget(self.commands)
        page.addWidget(left)
        right = W.QWidget()
        body = W.QVBoxLayout(right)
        body.setContentsMargins(6,0,0,0)
        card = W.QFrame()
        card.setObjectName("panel")
        controls = W.QVBoxLayout(card)
        self.heading = label("选择指令","title")
        self.code = label("","caption")
        self.code.setTextInteractionFlags(C.Qt.TextSelectableByMouse)
        line(controls,self.heading,None,self.code)
        self.live = label("等待底盘控制反馈")
        self.live.setStyleSheet("background:#eaf4fa; color:#125985; padding:5px")
        controls.addWidget(self.live)
        self.hint = label("","caption")
        controls.addWidget(self.hint)
        self.form_scroll = W.QScrollArea()
        self.form_scroll.setWidgetResizable(True)
        self.form_scroll.setFrameShape(W.QFrame.NoFrame)
        box = W.QWidget()
        self.form = W.QFormLayout(box)
        self.form.setContentsMargins(0,2,4,2)
        self.form.setFieldGrowthPolicy(W.QFormLayout.AllNonFixedFieldsGrow)
        self.form_scroll.setWidget(box)
        controls.addWidget(self.form_scroll)
        self.mode = W.QComboBox()
        self.duration = W.QSpinBox()
        self.duration.setRange(100,600000)
        self.duration.setSuffix(" ms")
        self.duration.setValue(2000)
        self.mode.currentIndexChanged.connect(self.sync)
        self.run = btn("执行",self.execute)
        self.update_btn = btn("更新参数",self.change)
        self.append_btn = btn("加入序列",self.append_step)
        self.replace_btn = btn("替换选中步",self.replace_step)
        line(controls,self.mode,self.duration,None,self.replace_btn,self.append_btn,self.update_btn,self.run)
        body.addWidget(card)
        self.workspace = W.QTabWidget()
        self.workspace.setSizePolicy(W.QSizePolicy.Expanding,W.QSizePolicy.Ignored)
        self.workspace.setMinimumHeight(168)
        body.addWidget(self.workspace,2)
        result = W.QWidget()
        layout = W.QVBoxLayout(result)
        self.reply_title = label("执行后在此查看返回值","section")
        self.reply_title.setSizePolicy(W.QSizePolicy.Ignored,W.QSizePolicy.Preferred)
        layout.addWidget(self.reply_title)
        self.reply = W.QTreeWidget()
        self.reply.setMinimumHeight(65)
        self.reply.setHeaderLabels(["状态项","返回值","原始字段"])
        self.reply.setAlternatingRowColors(True)
        self.reply.header().setSectionResizeMode(0,W.QHeaderView.ResizeToContents)
        self.reply.header().setSectionResizeMode(1,W.QHeaderView.Stretch)
        self.reply.header().setStretchLastSection(False)
        self.reply.header().setSectionResizeMode(2,W.QHeaderView.ResizeToContents)
        layout.addWidget(self.reply)
        self.workspace.addTab(result,"执行结果")
        seq = W.QWidget()
        layout = W.QVBoxLayout(seq)
        self.total = label("","section")
        self.total.setSizePolicy(W.QSizePolicy.Ignored,W.QSizePolicy.Preferred)
        layout.addWidget(self.total)
        self.queue = W.QTableWidget(0,3)
        self.queue.setMinimumHeight(65)
        self.queue.setHorizontalHeaderLabels(["动作","参数","时长 (ms)"])
        self.queue.horizontalHeader().setSectionResizeMode(1,W.QHeaderView.Stretch)
        for col in (0,2):
            self.queue.horizontalHeader().setSectionResizeMode(col,W.QHeaderView.ResizeToContents)
        self.queue.setSelectionBehavior(W.QAbstractItemView.SelectRows)
        self.queue.setSelectionMode(W.QAbstractItemView.SingleSelection)
        self.queue.setEditTriggers(W.QAbstractItemView.NoEditTriggers)
        self.queue.currentCellChanged.connect(self.sync)
        self.queue.cellDoubleClicked.connect(self.edit_step)
        layout.addWidget(self.queue)
        self.tools = [btn("编辑",self.edit_step),btn("复制",self.copy_step),
                      btn("上移",lambda:self.move_step(-1)),btn("下移",lambda:self.move_step(1)),
                      btn("删除",self.remove_step),btn("保存",self.save),btn("载入",self.load)]
        self.play = btn("运行序列",lambda:self.start(self.steps))
        for tool in [*self.tools,self.discover_btn,self.replace_btn,self.append_btn]:
            tool.setProperty("secondary",True)
        line(layout,*self.tools,None,self.play)
        self.workspace.addTab(seq,"定时序列")
        page.addWidget(right)
        page.setSizes([330,900])
        self.workspace.currentChanged.connect(self.sync)
        self.refresh_steps()
        return page

    def show_result(self,cmd,data,ok=True):
        title = self.specs.get(cmd,{}).get("title",cmd)
        self.reply_title.setText(time.strftime("%H:%M:%S   ")+title+("   ·   收到应答" if ok else "   ·   请求失败"))
        self.reply_title.setStyleSheet("color:"+("#156650" if ok else "#b63537"))
        self.reply.clear()

        def fill(parent,obj):
            for k,v in obj.items():
                nested = isinstance(v,dict)
                value = "" if nested else readable(k,v)
                item = W.QTreeWidgetItem(parent,[FIELDS.get(k,k),value,k])
                item.setToolTip(1,value)
                item.setForeground(2,G.QColor("#64788c"))
                if nested:
                    fill(item,v)
                    item.setExpanded(True)
                if (k in ("estop","bumper","remote","error") and v) or (k in ("valid","feedback_ok","safe") and v is False):
                    item.setForeground(1,G.QColor("#b63537"))
        fill(self.reply,data)
        if not ok:
            self.workspace.setCurrentIndex(0)
