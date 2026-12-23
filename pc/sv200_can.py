"""SV200 CAN byte stream: PCAN, SocketCAN, candump -L and python-can logs.
python pc/sv200_can.py --help
No commands transmitted. One event per sentence, never forward-fill missing values.
"""
import argparse
import json
import math
import os
import re
import struct
import sys
import time
import zlib
from collections import Counter
from contextlib import ExitStack
from functools import reduce
from operator import xor
from pathlib import Path

SYNC = b"\xaa\xcc\x48\x43"
START = re.compile(rb"\$|\xaa\xcc\x48\x43")
END = re.compile(rb"\*([0-9A-Fa-f]{2})")
TYPES = ("GGA", "GSA", "GSV", "RMC", "INSPVATZCB", "INSPVAXA")
INS_MODES = {0:"初始化", 1:"卫导/纯GNSS", 2:"组合导航", 3:"纯惯导"}
GNSS_MODES = {0:"不定位不定向", 1:"单点定位定向", 2:"伪距差分", 3:"组合推算",
              4:"RTK固定解", 5:"RTK浮点解", 6:"单点定位不定向", 7:"伪距差分不定向",
              8:"RTK固定解不定向", 9:"RTK浮点解不定向"}
GGA_QUALITY = {0:"无定位", 1:"单点定位", 2:"差分定位", 3:"PPS定位",
               4:"RTK固定解", 5:"RTK浮点解", 6:"推算", 7:"手动定位", 8:"模拟定位"}


def num(s):
    if s is None or s == "":
        return None
    v = float(s)
    return v if math.isfinite(v) else None


def coordinate(s, hemi, pos, neg):
    if not s or hemi not in (pos, neg):
        return None
    deg, minutes = divmod(float(s), 100)
    result = deg + minutes / 60
    if minutes >= 60 or not 0 <= result <= (90 if pos == "N" else 180):
        raise ValueError("coordinate")
    return result if hemi == pos else -result


def navigation(d):
    status = d["status"]
    ins_mode = None if status is None else status & 15
    gnss_mode = None if status is None else (status >> 4) & 15
    d["ins_mode"] = ins_mode
    d["gnss_mode"] = gnss_mode
    d["ins_mode_text"] = None if ins_mode is None else INS_MODES.get(ins_mode, f"未知({ins_mode})")
    d["gnss_mode_text"] = None if gnss_mode is None else GNSS_MODES.get(gnss_mode, f"未知({gnss_mode})")
    d["has_nav"] = status is not None and status != 0 and ins_mode in (1, 2, 3)
    return d


def ascii_data(body):
    fields = body.decode("ascii").split(",")
    header = fields[0]
    kind = "INSPVAXA" if header.endswith("INSPVAXA") else header[-3:]
    if kind not in TYPES:
        return None
    a = [s or None for s in fields[1:]]
    count = len(a)
    a.extend([None] * 32)

    def integer(i):
        return int(a[i]) if a[i] is not None else None

    d = dict(type=kind, header=header)
    if kind == "GGA":
        quality = integer(5)
        d.update(utc=a[0], lat=coordinate(a[1], a[2], "N", "S"),
                 lon=coordinate(a[3], a[4], "E", "W"), quality=quality,
                 quality_text=None if quality is None else GGA_QUALITY.get(quality, f"未知({quality})"),
                 satellites=integer(6), hdop=num(a[7]), altitude_m=num(a[8]),
                 geoid_m=num(a[10]), age_s=num(a[12]), station=a[13])
    elif kind == "RMC":
        status = a[1]
        d.update(utc=a[0], status=status,
                 status_text="有效" if status == "A" else "无效" if status == "V" else None,
                 lat=coordinate(a[2], a[3], "N", "S"),
                 lon=coordinate(a[4], a[5], "E", "W"), speed_knots=num(a[6]),
                 course_deg=num(a[7]), date_ddmmyy=a[8], variation_deg=num(a[9]),
                 variation_dir=a[10], mode=a[11], nav_status=a[12])
    elif kind == "GSA":
        d.update(mode=a[0], fix=integer(1), prns=[s for s in a[2:14] if s],
                 pdop=num(a[14]), hdop=num(a[15]), vdop=num(a[16]), system=a[17])
    elif kind == "GSV":
        total, part = integer(0), integer(1)
        if not total or not part or not 1 <= part <= total <= 99:
            raise ValueError("GSV index")
        signal = a[count-1] if (count-3) % 4 == 1 else None
        satellites = []
        for i in range(3, min(count-3, 19), 4):
            if a[i]:
                satellites.append(dict(prn=a[i], elevation_deg=num(a[i+1]),
                                       azimuth_deg=num(a[i+2]), snr=num(a[i+3])))
        d.update(parts=total, part=part, visible=integer(2), signal=signal,
                 satellites=satellites)
    else:
        # SV200-INS table 6-1, $OPTIINSPVAXA
        names = ("status week seconds lat lon alt_m vn ve vu roll pitch yaw ns ns2 age_s "
                 "std_lat std_lon std_alt std_vn std_ve std_vu std_roll std_pitch std_yaw")
        for i, key in enumerate(names.split()):
            d[key] = integer(i) if i in (0, 1, 12, 13) else num(a[i])
        navigation(d)
    return d


def binary_data(packet):
    # Table 6-6 header, table 6-7 packed little-endian payload.
    size, msg_id, header_week, tow_ms = struct.unpack_from("<HHHI", packet, 4)
    p = packet[22:-4]
    d = dict(type="INSPVATZCB", msg_id=msg_id, payload_bytes=size,
             header_week=header_week, header_ms=tow_ms, time_type=packet[18])

    def unpack(offset, fmt, keys):
        values = struct.unpack_from("<" + fmt, p, offset)
        for name, value in zip(keys.split(), values):
            d[name] = value if math.isfinite(value) else None

    unpack(0, "H3d", "week seconds lat lon")
    unpack(26, "26f", "alt_m undulation_m ve vn vu pitch roll yaw "
           "std_lat std_lon std_alt std_ve std_vn std_vu std_pitch std_roll std_yaw "
           "vgyro_x vgyro_y vgyro_z vacccar_x vacccar_y vacccar_z speed heading heading2")
    unpack(130, "Hf3Hf2H", "status age_s ns ns2 leaps hdop warning sensor_used")
    unpack(150, "6f", "gyro_x gyro_y gyro_z acc_x acc_y acc_z")
    if size >= 214:
        unpack(174, "10f", "vacc_x vacc_y vacc_z vel_x vel_y vel_z pdop vdop tdop gdop")
    return navigation(d)


def crc_mode(packet):
    data = packet[:-4]
    expected = int.from_bytes(packet[-4:], "little")
    for region, raw in (("frame", data), ("payload", data[22:])):
        if zlib.crc32(raw) == expected:
            return region + "/crc32"
        if zlib.crc32(raw, 0xffffffff) ^ 0xffffffff == expected:
            return region + "/init0-xor0"
    return None


class SV200:
    """One instance per bus. Call feed(can_id, data, timestamp_seconds) in RX order."""
    def __init__(self, can_id=0x123, gap=0.5, allow_unverified=False, msg_id=None):
        self.can_id, self.gap = can_id, gap
        self.allow_unverified, self.msg_id = allow_unverified, msg_id
        self.buf = bytearray()
        self.last = None
        self.stats = Counter()
        self.latest = {}
        self.groups = {}

    def snapshot(self, now, max_age=2.0):
        return {key: dict(age_s=now-event["rx_s"], stale=not 0 <= now-event["rx_s"] <= max_age,
                          event=event) for key, event in self.latest.items()}

    def _gsv(self, d, now):
        key = (d["header"], d["signal"])
        old, pages = self.groups.get(key, (now, {}))
        if d["part"] == 1 or now-old > 2 or now < old or (pages and
                (d["part"] <= max(pages) or pages[max(pages)]["parts"] != d["parts"]
                 or pages[max(pages)]["visible"] != d["visible"])):
            pages = {}
        pages[d["part"]] = dict(parts=d["parts"], visible=d["visible"], satellites=d["satellites"])
        self.groups[key] = now, pages
        d["complete"] = all(i in pages for i in range(1, d["parts"]+1))
        if d["complete"]:
            d["all_satellites"] = [s for i in range(1,d["parts"]+1) for s in pages[i]["satellites"]]
            del self.groups[key]

    def feed(self, can_id, data, timestamp=None):
        if can_id != self.can_id:
            return []
        now = time.time() if timestamp is None else timestamp
        if self.last is not None and (now < self.last or now-self.last > self.gap):
            if self.buf.startswith((b"$", b"\xaa")):
                self.stats["gap_reset"] += 1
            self.buf.clear()
        self.last = now
        self.stats["frames"] += 1
        self.buf.extend(data)
        out = []
        b = self.buf
        while b:
            match = START.search(b)
            if not match:
                # Retain only a possible partial sync word.
                keep = next((k for k in (3, 2, 1) if b.endswith(SYNC[:k])), 0)
                del b[:len(b)-keep]
                break
            del b[:match.start()]
            if b[0] == 36:
                end = END.search(b)
                nxt = START.search(b, 1)
                if nxt and (not end or nxt.start() < end.start()):
                    self.stats["truncated"] += 1
                    del b[:nxt.start()]
                    continue
                if not end:
                    if len(b) > 1024:
                        self.stats["overlong"] += 1
                        del b[:1]
                        continue
                    break
                body, check = bytes(b[1:end.start()]), int(end[1], 16)
                del b[:end.end()]
                if reduce(xor, body, 0) != check:
                    self.stats["bad_xor"] += 1
                    continue
                try:
                    d = ascii_data(body)
                except (ValueError, OverflowError):
                    self.stats["malformed"] += 1
                    continue
                if not d:
                    self.stats["other_ascii"] += 1
                    continue
                d["checksum"] = "xor"
                if d["type"] == "GSV":
                    self._gsv(d, now)
            else:
                if len(b) < 8:
                    break
                size, mid = struct.unpack_from("<HH", b, 4)
                if not 174 <= size <= 1024 or (self.msg_id is not None and mid != self.msg_id):
                    self.stats["other_binary"] += 1
                    del b[:1]
                    continue
                length = 26 + size
                if len(b) < length:
                    # A complete, checked ASCII sentence inside a short packet
                    # gives us a recovery point even if no more CAN frames arrive.
                    fresh = re.search(rb"\$([A-Z]+,[ -)\x2b-~]+)\*([0-9A-Fa-f]{2})", b)
                    if fresh and reduce(xor, fresh[1], 0) == int(fresh[2],16):
                        self.stats["truncated"] += 1
                        del b[:fresh.start()]
                        continue
                    break
                packet = bytes(b[:length])
                mode = crc_mode(packet)
                if not mode:
                    self.stats["bad_crc"] += 1
                    if not self.allow_unverified:
                        del b[:1]
                        continue
                d = binary_data(packet)
                d["checksum"] = mode or "UNVERIFIED"
                del b[:length if mode else 1]
            d["rx_s"] = now
            self.stats[d["type"]] += 1
            out.append(d)
            if d["checksum"] != "UNVERIFIED":
                key = d["header"] if "header" in d else d["type"]
                if d["type"] in ("GSA", "GSV"):
                    key += "/" + str(d.get("system") or d.get("signal") or "-")
                self.latest[key] = d
        return out


def replay(path):
    if path.suffix.lower() in (".trc", ".asc", ".blf"):
        import can
        with can.LogReader(str(path)) as reader:
            for m in reader:
                if not (m.is_extended_id or m.is_error_frame or m.is_remote_frame):
                    yield m.timestamp, m.arbitration_id, bytes(m.data)
        return
    with path.open(encoding="utf-8-sig") as stream:
        for i, line in enumerate(stream, 1):
            if not line.strip():
                continue
            mo = re.fullmatch(r"\(([\d.]+)\)\s+\S+\s+([a-fA-F0-9]{3,8})#([a-fA-F0-9]*)", line.strip())
            if not mo:
                raise ValueError(f"第 {i} 行格式不符，请用 candump -L")
            if len(mo[2]) == 3:
                yield float(mo[1]), int(mo[2], 16), bytes.fromhex(mo[3])


def main():
    cli = argparse.ArgumentParser(description="SV200 CAN 只接收，输出逐消息 JSON")
    cli.add_argument("--interface", choices=("pcan", "socketcan"),
                     default="pcan" if os.name == "nt" else "socketcan")
    cli.add_argument("--channel", help="PCAN_USBBUS1 或 can0")
    cli.add_argument("--bitrate", type=int, default=500000)
    cli.add_argument("--id", type=lambda x:int(x,0), default=0x123, help="标准帧 ID，默认 0x123")
    cli.add_argument("--msg-id", type=lambda x:int(x,0), help="限定二进制头 Message ID")
    cli.add_argument("--gap", type=float, default=0.5, help="片段最大间隔，秒")
    cli.add_argument("--allow-unverified", action="store_true", help="诊断模式，另输出 CRC 未验证的候选包")
    cli.add_argument("--read", type=Path, help="回放 candump -L / .trc / .asc / .blf")
    cli.add_argument("--raw", type=Path, help="保存匹配 ID 的原始帧，candump -L 格式")
    cli.add_argument("--out", type=Path, help="保存解析事件 JSONL")
    cli.add_argument("--seconds", type=float, default=0, help="实时监听时长，默认直到 Ctrl+C")
    cli.add_argument("--only", nargs="+", choices=TYPES, help="仅打印选定消息，文件仍保存全部")
    args = cli.parse_args()
    if not 0 <= args.id <= 2047 or args.gap <= 0 or args.seconds < 0:
        cli.error("检查标准帧 ID、gap、seconds")
    parser = SV200(args.id, args.gap, args.allow_unverified, args.msg_id)
    channel = args.channel or ("PCAN_USBBUS1" if args.interface=="pcan" else "can0")
    with ExitStack() as stack:
        if args.read:
            frames = replay(args.read)
        else:
            import can
            kwargs = {"bitrate":args.bitrate} if args.interface=="pcan" else {}
            bus = stack.enter_context(can.Bus(interface=args.interface, channel=channel,
                can_filters=[{"can_id":args.id,"can_mask":0x7ff,"extended":False}], **kwargs))

            def live():
                start = time.monotonic()
                while not args.seconds or time.monotonic()-start < args.seconds:
                    m = bus.recv(0.1)
                    if m and not (m.is_extended_id or m.is_remote_frame or m.is_error_frame):
                        yield m.timestamp, m.arbitration_id, bytes(m.data)
            frames = live()
        raw = stack.enter_context(args.raw.open("x", encoding="utf8")) if args.raw else None
        dst = stack.enter_context(args.out.open("x", encoding="utf8")) if args.out else None
        try:
            for stamp, fid, payload in frames:
                if fid != args.id:
                    continue
                if raw:
                    print(f"({stamp:.6f}) {channel} {fid:03X}#{payload.hex().upper()}",file=raw)
                for item in parser.feed(fid, payload, stamp):
                    text = json.dumps(item, allow_nan=False, separators=(",",":"))
                    if dst:
                        print(text, file=dst)
                    if not args.only or item["type"] in args.only:
                        print(text)
        except KeyboardInterrupt:
            pass
        finally:
            print("统计", dict(parser.stats), "缓存字节", len(parser.buf), file=sys.stderr)


if __name__ == "__main__":
    main()
