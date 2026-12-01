"""FW-mini-pro 原始 CAN 台架验证，Python 3.9+。先读 straight_then_crab()。
python chassis_probe.py demo sequence
python chassis_probe.py --help
Linux SocketCAN 使用标准库；Windows 实车使用 python-can 和相应 CAN 卡驱动。
"""
import argparse
import csv
import math
import operator
import re
import socket
import struct
import sys
import time
from dataclasses import dataclass
from datetime import datetime
from functools import reduce
from pathlib import Path

BODY, STEER = 0x18C4D1D0, 0x18C4D2D0
BODY_FB, STEER_FB = 0x18C4D1EF, 0x18C4D2EF
FRONT, REAR, IO = 0x18C4DCEF, 0x18C4DDEF, 0x18C4DAEF
WHEELS = dict(zip([0x18C4D6EF, 0x18C4D7EF, 0x18C4D8EF, 0x18C4D9EF], ["LF","LR","RR","RF"]))
IDS = {BODY, STEER, BODY_FB, STEER_FB, FRONT, REAR, IO, *WHEELS}
PERIOD = 0.020  # 运动控制 50 Hz；手册规定每帧间隔 10～50 ms
FRESH = 0.150
STOP_MPS, STOP_DPS = 0.010, 0.50
ANGLE_TOL = 2.0


@dataclass(frozen=True)
class Command:
    can_id: int
    gear: int
    speed: float
    angle: float
    side: float = 0.0

    def zero(self):
        # 虚拟轮模式下保持轮向，避免停车时自行转回零度。
        return Command(self.can_id, self.gear, 0, self.angle if self.can_id == STEER else 0)

def body(gear, vx=0, wz=0, vy=0):
    return Command(BODY, gear, vx, wz, vy)  # m/s, °/s, m/s

def wheel(gear, speed=0, angle=0):
    return Command(STEER, gear, speed, angle)  # m/s, °

def bcc(data):
    return reduce(operator.xor, data, 0)


@dataclass(frozen=True)
class RawFrame:
    can_id: int
    data: bytes
    extended: bool

    @property
    def description(self):
        kind = "EXT" if self.extended else "STD"
        return f"{kind} {self.can_id:X}  DLC {len(self.data)}  {self.data.hex(' ').upper()}"


def parse_raw_frame(id_text, data_text, extended=True):
    """Parse a classic CAN data frame. The payload includes any protocol counter and BCC."""
    digits = id_text.strip()
    if not re.fullmatch(r"(?:0[xX])?[0-9a-fA-F]{1,8}", digits):
        raise ValueError("CAN ID 应为十六进制数，如 18C4D1D0")
    fid = int(digits, 16)
    if fid > (0x1FFFFFFF if extended else 0x7FF):
        raise ValueError("CAN ID 超出所选帧格式范围")
    try:
        data = bytes.fromhex(data_text.strip())
    except ValueError:
        raise ValueError("数据应为两位一组的十六进制字节，可用空格分隔") from None
    if len(data) > 8:
        raise ValueError("经典 CAN 数据帧最多 8 字节")
    return RawFrame(fid, data, extended)

def encode(command, counter):
    bits = command.gear | ((counter & 15) << 52)
    for val, scale, shift in [(command.speed,1000,4),(command.angle,100,20),(command.side,1000,36)]:
        raw = round(val * scale)
        if not -32768 <= raw <= 32767:
            raise ValueError("数值超过协议有符号 16 位范围")
        bits |= (raw & 65535) << shift
    payload = bits.to_bytes(7, "little")
    return payload + bytes([bcc(payload)])

def signed16(bits, shift):
    value = (bits >> shift) & 65535
    return value - 65536 if value >= 32768 else value

def decode(fid, data):
    if len(data) != 8 or bcc(data[:7]) != data[7]:
        return {"valid": False}
    bits = int.from_bytes(data, "little")
    d = {"valid": True, "counter": (bits >> 52) & 15}
    if fid in (BODY, BODY_FB):
        d.update(gear=bits & 15, vx=signed16(bits,4)/1000, wz=signed16(bits,20)/100,
                 vy=signed16(bits,36)/1000)  # V1.1.4：横向和纵向均 0.001 m/s/bit
    elif fid in (STEER, STEER_FB):
        d.update(gear=bits & 15, speed=signed16(bits,4)/1000, angle=signed16(bits,20)/100)
    elif fid in (FRONT, REAR):
        d.update(left=signed16(bits,0)/100, right=signed16(bits,16)/100)
    elif fid in WHEELS:
        d.update(wheel=WHEELS[fid], speed=signed16(bits,0)/1000,
                 pulses=int.from_bytes(data[2:6], "little", signed=True))
    elif fid == IO:
        d.update(bumper=data[3]&63, estop=data[5]&1, remote=(data[5]>>1)&1,
                 charging=(data[5]>>2)&3)
    return d


class SocketCAN:
    def __init__(self, channel):
        self.s = socket.socket(socket.AF_CAN, socket.SOCK_RAW, socket.CAN_RAW)
        try:
            self.s.bind((channel,))
            self.s.setblocking(False)
        except BaseException:
            self.s.close()
            raise

    def send(self, fid, data, extended=True):
        wire_id = fid | 0x80000000 if extended else fid
        self.s.send(struct.pack("=IB3x8s", wire_id, len(data), data))

    def read(self):
        try:
            packet = self.s.recv(16)
        except BlockingIOError:
            return None
        fid, length, data = struct.unpack("=IB3x8s", packet)
        if fid & 0x60000000:  # RTR or error
            return None
        return RawFrame(fid & 0x1fffffff, data[:length], bool(fid & 0x80000000))

    def close(self):
        self.s.close()


class AdapterCAN:
    def __init__(self, interface, channel):
        import can
        self.can = can
        self.bus = can.Bus(interface=interface, channel=channel, bitrate=500000,
                           receive_own_messages=False, ignore_config=True)

    def send(self, fid, data, extended=True):
        self.bus.send(self.can.Message(arbitration_id=fid,data=data,is_extended_id=extended), timeout=0.005)

    def read(self):
        msg = self.bus.recv(timeout=0)
        if msg is None:
            return None
        if msg.is_remote_frame or msg.is_error_frame or msg.is_fd or not msg.is_rx:
            return None
        return RawFrame(msg.arbitration_id, bytes(msg.data), msg.is_extended_id)

    def close(self):
        self.bus.shutdown()


class Demo:
    """模拟反馈只验证软件流程。转向滞后、打滑和真实固件行为须实车测定。"""
    def __init__(self, fault):
        self.c = body(6)
        self.fault = fault
        self.pending = []
        self.counter = 0
        self.turn = 0.0
        self.due = 0

    def send(self, fid, data, extended=True):
        d = decode(fid, data)
        if not extended or fid not in (BODY, STEER) or not d["valid"]:
            return
        self.c = (body(d["gear"], d["vx"], d["wz"], d["vy"]) if fid == BODY
                  else wheel(d["gear"],d["speed"],d["angle"]))

    def read(self):
        if not self.pending and time.perf_counter() >= self.due:
            self.due = time.perf_counter() + .010
            c = self.c
            vx, vy, wz, u = c.speed, c.side, 0.0, c.speed
            if c.can_id == STEER:
                target = c.angle
            elif c.gear == 8 and (vx or vy):
                target, u = math.degrees(math.atan2(vy,vx)), math.hypot(vx,vy)
            else:
                target = 0
            if self.fault != "stuck-angle":
                self.turn += max(-10,min(10,target-self.turn))
            if c.can_id == STEER:
                vx = u*math.cos(math.radians(self.turn))
                if c.gear == 7:
                    vy = u*math.sin(math.radians(self.turn))
                elif c.gear == 5:
                    wz = math.degrees(u*math.sin(math.radians(self.turn))/.18)
            elif c.gear == 6:
                wz = c.angle
            n = self.counter
            self.counter = (n+1)%16
            # Saturate derived feedback to the representable range even for raw boundary inputs.
            vx, vy, u = [max(-32.768, min(32.767, v)) for v in (vx, vy, u)]
            wz = max(-327.68, min(327.67, wz))
            self.pending = [(BODY_FB,encode(body(c.gear,vx,wz,vy),n)),
                            (STEER_FB,encode(wheel(c.gear,u,self.turn),n))]
            for fid in (FRONT,REAR,IO):
                val = round(self.turn*100) if fid != IO else 0
                buf = struct.pack("<hhBBB",val,val,0,0,n<<4)
                self.pending.append((fid,buf+bytes([bcc(buf)])))
        if self.pending:
            fid, payload = self.pending.pop()
            return RawFrame(fid, payload, True)
        return None

    def close(self):
        pass


class Trial:
    def __init__(self, bus, simulated):
        self.bus, self.simulated = bus, simulated
        self.start = self.deadline = time.perf_counter()
        self.stage, self.rows, self.feedback, self.counters = "startup", [], {}, {}
        self.last_cmd = self.last_tx = None
        self.max_gap = 0
        self.conflict = False

    def record(self, direction, fid=None, data=b"", note="", gap=None):
        self.rows.append((time.perf_counter()-self.start,self.stage,direction,fid,data,note,gap))

    def mark(self, name):
        self.stage = name
        self.record("STEP",note=name)
        print(name,flush=True)
        if self.feedback and name not in ("monitor","观察控制权与初始停稳"):
            print("  进入步骤时的反馈", self.fresh(BODY_FB) or "—",
                  "前轴", self.fresh(FRONT) or "—", "后轴", self.fresh(REAR) or "—")

    def receive(self):
        for _ in range(256):
            frame = self.bus.read()
            if frame is None:
                return
            fid, data = frame.can_id, frame.data
            manual = self.stage == "手动 CAN"
            if not manual and (not frame.extended or fid not in IDS):
                continue
            self.record("RX",fid,data,note=("EXT" if frame.extended else "STD") if manual else "")
            if not frame.extended or fid not in IDS:
                continue
            d = decode(fid,data)
            if fid in (BODY,STEER) and self.stage != "monitor" and not manual:
                self.conflict = True
                raise RuntimeError("检测到其他运动指令发送源，退出主动测试")
            if d["valid"]:
                self.feedback[fid] = time.perf_counter(), d
            else:
                self.feedback.pop(fid,None)
        raise RuntimeError("接收积压，无法确定反馈时效")

    def fresh(self, fid):
        timestamp, data = self.feedback.get(fid,(-math.inf,{}))
        return data if time.perf_counter()-timestamp < FRESH else {}

    def stopped(self):
        d = self.fresh(BODY_FB)
        return bool(d and abs(d["vx"])<=STOP_MPS and abs(d["vy"])<=STOP_MPS and abs(d["wz"])<=STOP_DPS)

    def aligned(self, target):
        for fid in (FRONT,REAR):
            d = self.fresh(fid)
            if not d or any(abs(d[k]-target)>ANGLE_TOL for k in ("left","right")):
                return False
        return True

    def permit(self):
        io = self.fresh(IO)
        if not io or not self.fresh(BODY_FB):
            raise RuntimeError("车体或 I/O 反馈缺失、校验错误或超时")
        if any(io[k] for k in ("remote","estop","bumper","charging")):
            raise RuntimeError("遥控接管、急停、防撞条或充电状态有效")

    def transmit(self, c, cleanup=False):
        now = time.perf_counter()
        gap = (now-self.last_tx)*1000 if self.last_tx is not None else None
        if gap is not None:
            self.max_gap = max(self.max_gap,gap)
            if not cleanup and gap > 50:
                raise RuntimeError(f"发送调度超时 {gap:.1f} ms")
            if not cleanup and gap < 10:
                raise RuntimeError(f"发送调度过早 {gap:.1f} ms")
        n = (self.counters.get(c.can_id,0)+1)%16
        payload = encode(c,n)
        self.last_cmd = c
        self.bus.send(c.can_id,payload)
        self.last_tx, self.counters[c.can_id] = now, n
        self.record("TX",c.can_id,payload,gap=gap)

    def pace(self):
        self.deadline += PERIOD
        # 错过一个时隙后重新排期；同时留足 CAN 最小发送间隔，不追发。
        if self.deadline <= time.perf_counter():
            self.deadline = time.perf_counter()+PERIOD
        if self.last_tx is not None:
            self.deadline = max(self.deadline,self.last_tx+.011)
        time.sleep(max(0,self.deadline-time.perf_counter()))

    def ready(self):
        self.mark("观察控制权与初始停稳")
        end, since = time.perf_counter()+1.5, None
        while time.perf_counter()<end:
            self.receive()
            if self.stopped() and self.fresh(IO):
                self.permit()
                if since is None:
                    since=time.perf_counter()
                if time.perf_counter()-since >= .20:
                    return
            else:
                since=None
            self.pace()
        raise RuntimeError("起步条件未满足，缺少新鲜反馈或车辆尚未停稳")

    def until(self, name, c, predicate):
        self.mark(name)
        begin, since = time.perf_counter(), None
        while time.perf_counter()-begin < 3.0:
            self.receive()
            self.permit()
            self.transmit(c)
            # 所有判据使用本阶段新收到的数据；连续成立 200 ms 才切换。
            if time.perf_counter()-begin > FRESH and predicate():
                if since is None:
                    since=time.perf_counter()
                if time.perf_counter()-since >= .20:
                    self.pace()
                    return
            else:
                since=None
            self.pace()
        raise RuntimeError("等待反馈超时："+name)

    def move(self, name, c, seconds, guard=None):
        self.mark(name)
        end=time.perf_counter()+seconds
        begin, observed = time.perf_counter(), False
        while time.perf_counter()<end:
            self.receive()
            self.permit()
            if time.perf_counter()-begin > FRESH:
                d = self.fresh(BODY_FB if c.can_id==BODY else STEER_FB)
                targets = {"vx":c.speed,"vy":c.side,"wz":c.angle} if c.can_id==BODY else {"speed":c.speed}
                nonzero = [(k,v) for k,v in targets.items() if v]
                if d and all(d[k]*v > 0 and abs(d[k]) >= .2*abs(v) for k,v in nonzero):
                    observed = True
            if guard and not guard():
                raise RuntimeError("运动过程中轮角或档位反馈偏离")
            self.transmit(c)
            self.pace()
        if (c.speed or c.side or (c.can_id==BODY and c.angle)) and not observed:
            raise RuntimeError("未观察到与请求同向的运动反馈，请核对原始报文和车辆状态")

    def stop_wait(self, c):
        self.until("零速并等待停稳",c.zero(),self.stopped)

    def cleanup(self):
        if self.last_cmd is None or self.conflict:
            return
        self.mark("中止：请求零速")
        if self.last_tx is not None:
            time.sleep(max(0,self.last_tx+.011-time.perf_counter()))
        for _ in range(18):
            self.receive()
            io = self.fresh(IO)
            if io and io["remote"]:
                break
            self.transmit(self.last_cmd.zero(),cleanup=True)
            self.pace()
        print("最后车体速度反馈：", self.fresh(BODY_FB) or "未知")

    def monitor(self, seconds):
        self.mark("monitor")
        end, display=time.perf_counter()+seconds,0
        while time.perf_counter()<end:
            self.receive()
            if time.perf_counter()>=display:
                print("D1EF",self.fresh(BODY_FB) or "—","D2EF",self.fresh(STEER_FB) or "—",
                      "前轮角",self.fresh(FRONT) or "—","后轮角",self.fresh(REAR) or "—")
                print("控制权/急停/防撞",self.fresh(IO) or "—","四轮速度 m/s",
                      {name:self.fresh(fid).get("speed","—") for fid,name in WHEELS.items()})
                display=time.perf_counter()+.5
            self.pace()

    def save(self, stream):
        keys="valid counter gear vx vy wz speed angle left right wheel pulses bumper estop remote charging".split()
        writer=csv.writer(stream)
        writer.writerow(["source","elapsed_s","step","dir","id","hex","tx_gap_ms",*keys,"note"])
        for t,name,direction,fid,data,note,gap in self.rows:
            d=decode(fid,data) if fid in IDS and note!="STD" else {}
            writer.writerow(["DEMO" if self.simulated else "CAN",f"{t:.6f}",name,direction,
                             f"{fid:08X}" if fid is not None else "",data.hex(" ").upper(),
                             "" if gap is None else f"{gap:.3f}",*[d.get(k,"") for k in keys],note])


def straight_then_crab(p, seconds):
    """任务范例。正角向左；这个用例考察零速预转，不满足实测条件就中断。"""
    straight = body(6, vx=.10)
    sideways = wheel(7, speed=.10, angle=90)
    def crab_ready():
        return p.aligned(90) and p.fresh(STEER_FB).get("gear")==7
    p.until("06 直行准备",straight.zero(),
            lambda: p.stopped() and p.aligned(0) and p.fresh(BODY_FB).get("gear")==6)
    p.move("06 直行",straight,seconds)
    p.stop_wait(straight)
    p.until("07 零速预转至左 90 度",sideways.zero(),lambda: p.stopped() and crab_ready())
    p.move("07 左横移",sideways,seconds,guard=crab_ready)
    p.stop_wait(sideways)


def selftest():
    # 手册 38～41 页示例。最后两个示例的载荷按第 16 页协议表归入 D2。
    vectors=[
        (body(6,.5,-25),1,"461fc0630f0010e5"),
        (body(8,.3,0,-.3),4,"c812000040ed4f38"),
        (wheel(5,.3,-45),1,"c512c0e60e0010ef"),
        (wheel(7,-.5,30),4,"c7e08fbb00004053")]
    for c,n,expected in vectors:
        assert encode(c,n)==bytes.fromhex(expected)
        decoded=decode(c.can_id,bytes.fromhex(expected))
        assert decoded["valid"] and decoded["counter"]==n
    assert decode(BODY_FB,encode(vectors[1][0],4))["vy"]==-.3
    assert decode(STEER_FB,encode(vectors[3][0],4))["speed"]==-.5
    assert decode(STEER_FB,encode(vectors[3][0],4))["angle"]==30
    assert not decode(BODY_FB,bytes.fromhex("461fc0630f001000"))["valid"]
    assert decode(BODY_FB,encode(body(6),16))["counter"]==0
    print("四组手册向量、符号与缩放、校验和、计数回绕通过。")

def parse_args():
    parser=argparse.ArgumentParser(description=__doc__,formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("backend",choices=["selftest","demo","can"])
    parser.add_argument("task",nargs="?",default="monitor",
                        choices=["monitor","sequence","body-turn","body-crab","wheel-turn","wheel-crab"])
    parser.add_argument("--interface",default="socketcan",help="socketcan 或 python-can 接口，例如 pcan")
    parser.add_argument("--channel",default="can0",help="例如 can0 或 PCAN_USBBUS1")
    parser.add_argument("--seconds",type=float,help="每个运动段 0.4～5 s；只读观察 0.1～120 s")
    parser.add_argument("--vx",type=float,help="车体纵速 m/s")
    parser.add_argument("--vy",type=float,help="车体左向速度 m/s")
    parser.add_argument("--wz",type=float,help="偏航角速度 °/s，逆时针为正")
    parser.add_argument("--speed",type=float,help="虚拟轮速度 m/s")
    parser.add_argument("--angle",type=float,help="虚拟轮角度 °，向左为正")
    parser.add_argument("--fault",choices=["stuck-angle"],help="仅 demo，模拟轮角不动")
    parser.add_argument("--log-dir",type=Path,default=Path("can_logs"))
    args=parser.parse_args()
    if args.fault and args.backend!="demo":
        parser.error("--fault 仅用于 demo")
    monitor=args.task=="monitor"
    if args.seconds is None:
        args.seconds=5 if monitor else 1
    lo,hi=(.1,120) if monitor else (.4,5)
    if not lo<=args.seconds<=hi:
        parser.error(f"--seconds 应在 {lo}～{hi} 之间")
    allowed={"body-turn":{"vx","wz"},"body-crab":{"vx","vy"},
             "wheel-turn":{"speed","angle"},"wheel-crab":{"speed","angle"}}.get(args.task,set())
    for key,limit in dict(vx=.3,vy=.3,speed=.3,wz=30,angle=90).items():
        v=getattr(args,key)
        if v is not None and (key not in allowed or not -limit<=v<=limit):
            parser.error(f"未启用或超出台架试验范围的参数 --{key}")
    if args.task in ("body-crab","body-turn") and math.hypot(args.vx or 0,args.vy or 0)>.3:
        parser.error("台架合成速度上限 0.3 m/s")
    return args

def run_probe(args, trial_type=Trial, on_log=None):
    if args.backend=="selftest":
        selftest()
        return 0
    args.log_dir.mkdir(parents=True,exist_ok=True)
    path=args.log_dir/(datetime.now().strftime("%Y%m%d_%H%M%S_%f")+f"_{args.backend}_{args.task}.csv")
    if args.backend=="demo":
        bus=Demo(args.fault)
    elif args.interface=="socketcan":
        if not hasattr(socket,"AF_CAN"):
            raise RuntimeError("本机无 SocketCAN；Windows 可指定 --interface pcan --channel PCAN_USBBUS1")
        bus=SocketCAN(args.channel)
    else:
        bus=AdapterCAN(args.interface,args.channel)
    p=trial_type(bus,args.backend=="demo")
    try:
        with path.open("x",newline="",encoding="utf-8-sig") as stream:
            if on_log:
                on_log(path.resolve())
            print("日志",path.resolve())
            try:
                if args.task=="monitor":
                    p.monitor(args.seconds)
                elif args.task=="manual":
                    p.manual(args.seconds)
                else:
                    p.ready()
                    if args.task=="sequence":
                        straight_then_crab(p,args.seconds)
                    else:
                        commands={"body-turn":body(6,args.vx or 0,args.wz or 0),
                                  "body-crab":body(8,args.vx or 0,vy=args.vy or 0),
                                  "wheel-turn":wheel(5,args.speed or 0,args.angle or 0),
                                  "wheel-crab":wheel(7,args.speed or 0,args.angle or 0)}
                        c=commands[args.task]
                        feedback_id = BODY_FB if c.can_id == BODY else STEER_FB
                        p.until(
                            f"零速切档并确认 {c.gear:02d} 档",
                            c.zero(),
                            lambda: p.stopped() and p.fresh(feedback_id).get("gear") == c.gear,
                        )
                        p.move(args.task,c,args.seconds)
                        p.stop_wait(c)
                p.record("END",note="流程结束；物理效果须对照实车记录")
                return 0
            except (Exception,KeyboardInterrupt) as exc:
                msg=str(exc) or "用户中断"
                p.record("ABORT",note=msg)
                print(msg,file=sys.stderr)
                try:
                    p.cleanup()
                except (Exception,KeyboardInterrupt) as stop_err:
                    p.record("ERROR",note=f"停车请求未完成 {stop_err}")
                    print("停车未确认",file=sys.stderr)
                return 2
            finally:
                p.save(stream)
                print(f"最大主机 TX 间隔 {p.max_gap:.2f} ms；共记录 {len(p.rows)} 行")
    finally:
        bus.close()

def main():
    if len(sys.argv)==1:
        from chassis_ui import launch
        return launch()
    return run_probe(parse_args())

if __name__=="__main__":
    try:
        sys.exit(main())
    except (ImportError,OSError,RuntimeError,ValueError) as exc:
        sys.exit(str(exc))
