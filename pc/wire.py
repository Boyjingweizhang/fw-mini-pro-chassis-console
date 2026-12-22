"""Vehicle TCP v1, shared by GUI and integration tests."""
import json
import struct
import time
from PyQt5 import QtCore as C, QtNetwork as N

HEADER = struct.Struct("!HBBBBHII")
MAX_BODY = 1 << 20


def frame(kind, seq, obj):
    data = json.dumps(obj, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
    if len(data) > MAX_BODY:
        raise ValueError("消息过长")
    return HEADER.pack(0x5643, 1, kind, 1, 0, 0, seq, len(data)) + data


def extract(buf):
    while len(buf) >= HEADER.size:
        magic, ver, kind, enc, flags, reserved, seq, size = HEADER.unpack_from(buf)
        if (magic, ver, enc, flags, reserved) != (0x5643, 1, 1, 0, 0) or not 0 < size <= MAX_BODY:
            raise ValueError("帧头不兼容")
        end = HEADER.size + size
        if len(buf) < end:
            return
        obj = json.loads(buf[HEADER.size:end].decode())
        if not isinstance(obj, dict):
            raise ValueError("消息体须为对象")
        del buf[:end]
        yield kind, seq, obj


class Link(C.QObject):
    message = C.pyqtSignal(str, dict)
    note = C.pyqtSignal(str)
    online = C.pyqtSignal(bool)

    def __init__(self):
        super().__init__()
        self.sock = N.QTcpSocket(self)
        # The vehicle endpoint is a direct TCP peer on the LAN or a local tunnel.
        self.sock.setProxy(N.QNetworkProxy(N.QNetworkProxy.NoProxy))
        self.sock.setReadBufferSize(MAX_BODY + HEADER.size)
        self.buf = bytearray()
        self.pending = {}
        self.seq = 0
        self.sock.connected.connect(lambda: self.online.emit(True))
        self.sock.disconnected.connect(self.reset)
        self.sock.errorOccurred.connect(lambda _: self.drop(self.sock.errorString()))
        self.sock.readyRead.connect(self.read)
        self.watch = C.QTimer(self)
        self.watch.timeout.connect(self.check)
        self.watch.start(500)

    def reset(self):
        self.buf.clear()
        self.pending.clear()
        self.online.emit(False)

    def drop(self, reason):
        self.sock.abort()
        self.reset()
        self.note.emit(reason)

    def check(self):
        if self.pending and time.monotonic() - next(iter(self.pending.values()))[1] > 5:
            self.drop("应答超时，连接已关闭")

    def request(self, cmd, **params):
        if self.sock.state() != N.QAbstractSocket.ConnectedState:
            self.note.emit("尚未连接")
            return
        if self.sock.bytesToWrite() > 65536 or len(self.pending) >= 64:
            self.drop("发送积压，停止续期")
            return
        self.seq = self.seq % 0xffffffff + 1
        try:
            data = frame(1, self.seq, dict(cmd=cmd, params=params))
        except ValueError as exc:
            self.note.emit(str(exc))
            return
        self.pending[self.seq] = cmd, time.monotonic()
        if self.sock.write(data) != len(data):
            self.drop("写入失败")

    def read(self):
        self.buf.extend(bytes(self.sock.readAll()))
        try:
            for kind, seq, obj in extract(self.buf):
                if kind in (2, 7):
                    cmd, _ = self.pending.pop(seq)
                elif kind in (3, 4):
                    cmd = "@state" if kind == 3 else "@event"
                else:
                    raise ValueError("不支持的消息类型")
                self.message.emit(cmd, obj)
        except (ValueError, KeyError, RecursionError) as exc:
            self.drop("协议异常 " + str(exc))
