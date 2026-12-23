#!/usr/bin/env python3
"""工业机 SocketCAN SV200 只读监控（不发送任何 CAN 帧）。

默认自动选择已 UP 的 can1/can2/can0；也可用 --channel 指定。
复用同目录 sv200_can.py 的 SV200 字节流解析器。

示例:
  sudo ip link set can1 type can bitrate 500000
  sudo ip link set can1 up
  python3 pc/sv200_monitor.py --channel can1 --seconds 10

接口运行中掉线（USB 拔出或 link down）时每秒重试，恢复后继续解析。
"""
import argparse
import errno
import json
import os
import select
import socket
import struct
import sys
import time
from collections import Counter
from pathlib import Path

try:
    from sv200_can import SV200
except ImportError as exc:
    raise SystemExit("需要同目录的 sv200_can.py: " + str(exc))

FRAME = struct.Struct("=IB3x8s")
FLAGS = socket.CAN_EFF_FLAG | socket.CAN_RTR_FLAG | socket.CAN_ERR_FLAG
CANDIDATES = ("can1", "can2", "can0")


def interface_state(name):
    base = Path("/sys/class/net") / name
    if not base.exists():
        return False, "missing"
    try:
        flags = int((base / "flags").read_text().strip(), 16)
    except (OSError, ValueError):
        return False, "unknown"
    return bool(flags & 1), "up" if flags & 1 else "down"


def choose_channel(requested):
    if requested:
        return requested
    for name in CANDIDATES:
        up, _ = interface_state(name)
        if up:
            return name
    return "can1"


def open_socket(channel, can_id):
    up, state = interface_state(channel)
    if not up:
        raise RuntimeError(f"接口 {channel} 不存在或未启用({state})；请先执行: "
                           f"sudo ip link set {channel} type can bitrate 500000 && "
                           f"sudo ip link set {channel} up")
    sock = socket.socket(socket.AF_CAN, socket.SOCK_RAW, socket.CAN_RAW)
    try:
        # can_filter {can_id, can_mask}: 只接收指定标准帧 ID。
        sock.setsockopt(socket.SOL_CAN_RAW, socket.CAN_RAW_FILTER,
                        struct.pack("=II", can_id, 0x7FF))
        sock.bind((channel,))
        sock.setblocking(False)
    except OSError:
        sock.close()
        raise
    return sock


def latest_of(parser, kind):
    for event in parser.latest.values():
        if event.get("type") == kind:
            return event
    return None


def fnum(value, spec):
    return "None" if value is None else format(value, spec)


def summary_line(parser, raw_frames, raw_delta, elapsed, msgs):
    parts = [f"frames={raw_delta / elapsed:.1f}/s", f"total={raw_frames}"]
    rmc = latest_of(parser, "RMC")
    if rmc:
        parts.append(f"RMC {rmc.get('status')} lat={fnum(rmc.get('lat'), '.7f')} "
                     f"lon={fnum(rmc.get('lon'), '.7f')}")
    gsas = {}
    gsvs = {}
    for event in parser.latest.values():
        if event.get("type") == "GSA":
            gsas[event.get("system")] = event.get("fix")
        elif event.get("type") == "GSV":
            gsvs[(event.get("header"), event.get("signal"))] = event
    if gsas:
        parts.append("GSA fix=" + ",".join(f"{k}:{v}" for k, v in sorted(gsas.items(), key=str)))
    if gsvs:
        visible = sum(e.get("visible") or 0 for e in gsvs.values())
        sats = sum(len(e.get("satellites") or []) for e in gsvs.values())
        parts.append(f"GSV groups={len(gsvs)} visible={visible} sats={sats}")
    ins = latest_of(parser, "INSPVATZCB")
    if ins:
        parts.append(
            f"INS [{ins.get('ins_mode_text') or '未知'}/{ins.get('gnss_mode_text') or '未知'}] "
            f"status={ins.get('status')} ns={ins.get('ns')} "
            f"lat={fnum(ins.get('lat'), '.7f')} lon={fnum(ins.get('lon'), '.7f')} "
            f"alt={fnum(ins.get('alt_m'), '.3f')} yaw={fnum(ins.get('yaw'), '.2f')} "
            f"acc=({fnum(ins.get('acc_x'), '.3f')},{fnum(ins.get('acc_y'), '.3f')},"
            f"{fnum(ins.get('acc_z'), '.3f')}) gyro=({fnum(ins.get('gyro_x'), '.4f')},"
            f"{fnum(ins.get('gyro_y'), '.4f')},{fnum(ins.get('gyro_z'), '.4f')})")
    if msgs:
        parts.append("msgs=" + ",".join(f"{k}:{msgs[k]}" for k in sorted(msgs)))
    return " | ".join(parts)


def main():
    cli = argparse.ArgumentParser(description="SV200 SocketCAN 只读监控（热插拔重连，不发送 CAN 帧）")
    cli.add_argument("--channel", help="can1 / can2 / can0；默认自动选择已 UP 的接口")
    cli.add_argument("--can-id", type=lambda x: int(x, 0), default=0x123, help="标准帧 ID，默认 0x123")
    cli.add_argument("--seconds", type=float, default=0, help="运行时长，0 表示直到 Ctrl+C")
    cli.add_argument("--interval", type=float, default=1.0, help="摘要打印周期，默认 1 秒")
    cli.add_argument("--json", action="store_true", help="额外逐条输出解析后的 JSON")
    cli.add_argument("--no-reconnect", action="store_true", help="接口掉线后退出而不是重连")
    cli.add_argument("--gap", type=float, default=0.5, help="片段最大间隔，秒")
    cli.add_argument("--msg-id", type=lambda x: int(x, 0), help="限定二进制头 Message ID")
    args = cli.parse_args()
    if not 0 <= args.can_id <= 0x7FF:
        cli.error("--can-id 必须是标准帧 ID (0..0x7FF)")
    if args.seconds < 0 or args.interval <= 0 or args.gap <= 0:
        cli.error("检查 seconds / interval / gap")

    channel = choose_channel(args.channel)
    parser = SV200(args.can_id, args.gap, False, args.msg_id)
    start = time.monotonic()
    deadline = start + args.seconds if args.seconds else None
    last_summary = start
    last_check = start
    raw_frames = 0
    delta_frames = 0
    interval_msgs = Counter()
    sock = None
    reconnects = 0

    def close_socket(reason=None):
        nonlocal sock
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass
            sock = None
        if reason:
            print(f"[{time.strftime('%H:%M:%S')}] {reason}", file=sys.stderr, flush=True)

    while deadline is None or time.monotonic() < deadline:
        now = time.monotonic()
        if sock is None:
            try:
                sock = open_socket(channel, args.can_id)
                parser.buf.clear()
                parser.last = None
                print(f"[{time.strftime('%H:%M:%S')}] 已连接 {channel} (只读, CAN ID 0x{args.can_id:X})",
                      file=sys.stderr, flush=True)
            except (OSError, RuntimeError) as exc:
                if args.no_reconnect and reconnects:
                    return 1
                print(f"[{time.strftime('%H:%M:%S')}] 等待接口 {channel}: {exc}",
                      file=sys.stderr, flush=True)
                if args.no_reconnect:
                    return 2
                reconnects += 1
                time.sleep(min(1.0, max(0.0, deadline - now) if deadline else 1.0))
                continue

        if now - last_check >= 1.0:
            last_check = now
            up, state = interface_state(channel)
            if not up:
                close_socket(f"接口 {channel} 已断开({state})，等待恢复")
                if args.no_reconnect:
                    return 1
                reconnects += 1
                continue
        ready, _, _ = select.select([sock], [], [], 0.2)
        if ready:
            for _ in range(256):
                try:
                    buf = sock.recv(16)
                except BlockingIOError:
                    break
                except OSError as exc:
                    if exc.errno in (errno.ENODEV, errno.ENETDOWN, errno.ENETRESET,
                                     errno.ENXIO, errno.EBADF):
                        close_socket(f"读接口 {channel} 失败: {exc.strerror}，等待恢复")
                        if args.no_reconnect:
                            return 1
                        reconnects += 1
                        break
                    raise
                if len(buf) != 16:
                    continue
                can_id, dlc, data = FRAME.unpack(buf)
                if can_id & FLAGS:
                    continue
                if (can_id & 0x1FFFFFFF) != args.can_id:
                    continue
                dlc &= 0x0F
                if dlc > 8:
                    continue
                stamp = time.time()
                raw_frames += 1
                delta_frames += 1
                for item in parser.feed(args.can_id, data[:dlc], stamp):
                    interval_msgs[item["type"]] += 1
                    if args.json:
                        print(json.dumps(item, allow_nan=False, separators=(",", ":")), flush=True)

        now = time.monotonic()
        if now - last_summary >= args.interval:
            elapsed = max(now - last_summary, 1e-6)
            print(f"[{time.strftime('%H:%M:%S')}] {channel} | "
                  + summary_line(parser, raw_frames, delta_frames, elapsed, interval_msgs),
                  flush=True)
            last_summary = now
            delta_frames = 0
            interval_msgs.clear()

    close_socket()
    print("统计", dict(parser.stats), "原始帧", raw_frames, "重连", reconnects,
          "缓存字节", len(parser.buf), file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
