"""Run against an isolated vehicle_server demo. Uses only Python stdlib."""
import argparse
import json
import socket
import struct

HEADER = struct.Struct("!HBBBBHII")
MAX_BODY = 1 << 20


def request(seq, cmd, **params):
    raw = json.dumps(dict(cmd=cmd, params=params), ensure_ascii=False).encode()
    return HEADER.pack(0x5643,1,1,1,0,0,seq,len(raw))+raw


def header(seq, length, magic=0x5643, version=1, kind=1, encoding=1, flags=0, reserved=0):
    return HEADER.pack(magic,version,kind,encoding,flags,reserved,seq,length)


def exact(sock, n):
    data = bytearray()
    while len(data)<n:
        chunk = sock.recv(n-len(data))
        if not chunk:
            raise EOFError("peer disconnected")
        data.extend(chunk)
    return data


def receive(sock, kind, seq=None):
    magic,v,k,e,f,r,s,n = HEADER.unpack(exact(sock,16))
    assert (magic,v,k,e,f,r)==(0x5643,1,kind,1,0,0), (k,s,n)
    assert seq is None or seq==s
    assert 0<n<=MAX_BODY
    obj = json.loads(exact(sock,n))
    if kind==2:
        assert obj["ok"], obj
        return obj["data"]
    return obj


def expect_bad_header(addr, seq, raw):
    with socket.create_connection(addr,3) as sock:
        sock.sendall(raw)
        assert receive(sock,7,seq)["error"]=="BAD_HEADER"
        assert sock.recv(1)==b""


def main(addr):
    with socket.create_connection(addr,3) as first, socket.create_connection(addr,3) as second:
        data = request(1,"system.get_status")
        first.sendall(data[:7])
        first.sendall(data[7:]+request(2,"system.echo",text="工控机"))
        status = receive(first,2,1)
        assert status["mode"] in ("monitor","control") and isinstance(status["can_tx"],bool), status
        print("status",status)
        assert receive(first,2,2)=={"text":"工控机"}
        first.sendall(request(3,"demo.set_value",value=101)+request(4,"missing"))
        assert receive(first,7,3)["error"]=="INVALID_PARAM"
        assert receive(first,7,4)["error"]=="UNKNOWN_COMMAND"

        # UTF-16 code-unit boundary for system.echo (256 accepted, 257 rejected).
        first.sendall(request(30,"system.echo",text="中"*256))
        assert receive(first,2,30)=={"text":"中"*256}
        first.sendall(request(31,"system.echo",text="中"*257))
        assert receive(first,7,31)["error"]=="INVALID_PARAM"
        first.sendall(request(32,"system.echo",text="😀"*128))
        assert receive(first,2,32)=={"text":"😀"*128}
        first.sendall(request(33,"system.echo",text="😀"*129))
        assert receive(first,7,33)["error"]=="INVALID_PARAM"

        # Parameter validation and readback.
        first.sendall(request(34,"system.list_parameters"))
        assert receive(first,2,34)["items"][0]["value"]==1
        first.sendall(request(35,"parameter.set",name="demo.scale",value=2.5))
        assert receive(first,2,35)=={"name":"demo.scale","value":2.5}
        first.sendall(request(36,"system.list_parameters"))
        assert receive(first,2,36)["items"][0]["value"]==2.5
        first.sendall(request(37,"parameter.set",name="demo.scale",value=11)
                      +request(38,"parameter.set",name="other",value=1)
                      +request(39,"parameter.set",name="demo.scale"))
        assert receive(first,7,37)["error"]=="INVALID_PARAM"
        assert receive(first,7,38)["error"]=="INVALID_PARAM"
        assert receive(first,7,39)["error"]=="INVALID_PARAM"

        # Dynamic discovery: new command fields, units, disabled reason and topic.
        first.sendall(request(43,"system.list_commands")
                      +request(44,"system.list_topics"))
        commands = {x["name"]:x for x in receive(first,2,43)["items"]}
        topics = {x["name"]:x for x in receive(first,2,44)["items"]}
        preview = commands["demo.preview"]
        fields = {x["name"]:x for x in preview["params"]}
        assert preview["available"] is True and preview["reason"] is None
        assert fields["distance"]["unit"]=="m" and fields["distance"]["min"]==0
        assert fields["distance"]["max"]==10 and fields["distance"]["default"]==1
        assert fields["profile"]["options"]==["smooth","fast"]
        assert commands["demo.calibrate"]["available"] is False
        assert commands["demo.calibrate"]["reason"]=="未连接模拟标定设备"
        assert topics["device.state"]["max_hz"]==5

        first.sendall(request(45,"demo.preview",distance=2.5,profile="fast"))
        assert receive(first,2,45)=={"distance":2.5,"profile":"fast"}
        first.sendall(request(46,"demo.preview",distance=10.1,profile="fast")
                      +request(47,"demo.preview",distance=2,profile="other")
                      +request(48,"demo.preview",distance=2)
                      +request(49,"demo.calibrate"))
        assert receive(first,7,46)["error"]=="INVALID_PARAM"
        assert receive(first,7,47)["error"]=="INVALID_PARAM"
        assert receive(first,7,48)["error"]=="INVALID_PARAM"
        assert receive(first,7,49)["error"]=="UNAVAILABLE"
        first.sendall(request(50,"device.get_status"))
        assert receive(first,2,50)=={"valid":False,"reason":"not_connected"}
        first.sendall(request(51,"subscribe",topics=[dict(name="device.state",hz=5)]))
        receive(first,2,51)
        sample = receive(first,3)
        while sample["topic"]!="device.state":
            sample = receive(first,3)
        assert sample["data"]=={"valid":False,"reason":"not_connected"}
        first.sendall(request(52,"subscribe",topics=[]))
        receive(first,2,52)

        # Chassis and SV200 snapshots are available regardless of whether CAN is configured.
        first.sendall(request(60,"system.list_commands")+request(61,"system.list_topics"))
        commands = {x["name"]:x for x in receive(first,2,60)["items"]}
        topics = {x["name"]:x for x in receive(first,2,61)["items"]}
        assert "chassis.get_status" in commands and "sv200.get_status" in commands
        assert "chassis.get_control" in commands
        for name in ("chassis.unlock","chassis.park","chassis.stop",
                     "chassis.velocity","chassis.steering","chassis.pre_steer","chassis.raw_can"):
            assert name in commands, name
            assert commands[name]["requires_control"] is True, name
        assert commands["chassis.velocity"]["modes"]==["continuous","timed"]
        assert commands["chassis.steering"]["modes"]==["continuous","timed"]
        assert topics["sv200.state"]["max_hz"]==10
        assert topics["chassis.control"]["max_hz"]==10
        first.sendall(request(62,"chassis.get_status"))
        chassis = receive(first,2,62)
        for key in ("channel","bound","error","rx","invalid","valid"):
            assert key in chassis, key
        for key in ("battery","battery_flags","drive_motor_current",
                    "steer_motor_current","fault"):
            if key in chassis:
                assert "valid" in chassis[key] and "age_ms" in chassis[key], key
        first.sendall(request(63,"sv200.get_status"))
        sv200 = receive(first,2,63)
        for key in ("channel","bound","error","rx","invalid","valid","stats"):
            assert key in sv200, key
        assert isinstance(sv200["stats"],dict)
        if "ins" in sv200:
            for key in ("ins_mode","gnss_mode","ins_mode_text","gnss_mode_text","has_nav"):
                assert key in sv200["ins"], key
        if "gga" in sv200:
            assert "quality_text" in sv200["gga"]
        first.sendall(request(64,"subscribe",topics=[dict(name="sv200.state",hz=10)]))
        receive(first,2,64)
        sample = receive(first,3)
        while sample["topic"]!="sv200.state":
            sample = receive(first,3)
        assert "valid" in sample["data"] and "stats" in sample["data"]
        first.sendall(request(65,"subscribe",topics=[]))
        receive(first,2,65)
        first.sendall(request(66,"chassis.get_control"))
        control = receive(first,2,66)
        for key in ("enabled","raw_enabled","state","target","tx"):
            assert key in control, key
        first.sendall(request(67,"subscribe",topics=[dict(name="chassis.control",hz=10)]))
        receive(first,2,67)
        sample = receive(first,3)
        while sample["topic"]!="chassis.control":
            sample = receive(first,3)
        assert "enabled" in sample["data"] and "tx" in sample["data"]
        first.sendall(request(68,"subscribe",topics=[]))
        receive(first,2,68)

        # Subscription rates must be integers within advertised limits.
        first.sendall(request(40,"subscribe",topics=[dict(name="demo.state",hz=1.5)]))
        assert receive(first,7,40)["error"]=="INVALID_TOPIC_OR_RATE"
        first.sendall(request(41,"subscribe",topics=[dict(name="demo.state",hz=21)]))
        assert receive(first,7,41)["error"]=="INVALID_TOPIC_OR_RATE"
        first.sendall(request(42,"subscribe",topics=[dict(name="missing.topic",hz=1)]))
        assert receive(first,7,42)["error"]=="INVALID_TOPIC_OR_RATE"

        # Continuous status queries keep sequence pairing stable.
        last_uptime = -1
        for seq in range(50,60):
            first.sendall(request(seq,"system.get_status"))
            status = receive(first,2,seq)
            assert status["mode"]=="monitor" and status["can_tx"] is False, status
            assert status["uptime_ms"]>=last_uptime
            last_uptime = status["uptime_ms"]

        step = dict(name="demo.set_value",args={"value":7},duration_ms=0)
        first.sendall(request(5,"START",steps=[step]))
        action = receive(first,2,5)["action_id"]
        second.sendall(request(6,"START",steps=[step]))
        assert receive(second,7,6)["error"]=="BUSY"
        assert receive(first,4)["reason"]=="expired"
        first.sendall(request(7,"KEEPALIVE",action_id=action))
        assert receive(first,7,7)["error"]=="NO_CONTROL"
        first.sendall(request(8,"START",steps=[dict(step,duration_ms=100)]))
        receive(first,2,8)
        assert receive(first,4)["reason"]=="completed"
        second.sendall(request(9,"START",steps=[step]))
        receive(second,2,9)
        second.close()
        first.sendall(request(10,"subscribe",topics=[dict(name="demo.state",hz=10)]))
        receive(first,2,10)
        for _ in range(6):
            sample = receive(first,3)
            if not sample["data"]["action_id"] and sample["data"]["value"]==0:
                break
        else:
            raise AssertionError("demo output not reset")

    # Malformed JSON body is rejected without disconnecting, then the connection still works.
    with socket.create_connection(addr,3) as sock:
        body = b"{not json"
        sock.sendall(header(11,len(body))+body)
        assert receive(sock,7,11)["error"]=="INVALID_JSON"
        body = b"[]"
        sock.sendall(header(12,len(body))+body)
        assert receive(sock,7,12)["error"]=="INVALID_JSON"
        sock.sendall(request(13,"system.get_status"))
        assert receive(sock,2,13)["mode"]=="monitor"

    # Truncated frame followed by disconnect must not disturb later clients.
    with socket.create_connection(addr,3) as sock:
        sock.sendall(request(14,"system.get_status")[:10])
    with socket.create_connection(addr,3) as sock:
        sock.sendall(request(15,"system.get_status"))
        assert receive(sock,2,15)["mode"]=="monitor"

    # Header incompatibilities: wrong version, magic, type, encoding, zero/oversized length.
    expect_bad_header(addr,16,header(16,2,version=2)+b"{}")
    expect_bad_header(addr,17,header(17,2,magic=0x5644)+b"{}")
    expect_bad_header(addr,18,header(18,2,kind=2)+b"{}")
    expect_bad_header(addr,19,header(19,2,encoding=2)+b"{}")
    expect_bad_header(addr,20,header(20,0))
    expect_bad_header(addr,21,header(21,MAX_BODY+1))
    print("PASS: framing, echo, length limits, validation, subscription, continuous status, "
          "malformed frames, reconnect, exclusive control, expiry, timed completion, cleanup")


if __name__=="__main__":
    if not __debug__:
        raise SystemExit("Do not run with -O")
    parser = argparse.ArgumentParser()
    parser.add_argument("host",nargs="?",default="127.0.0.1")
    parser.add_argument("--port",type=int,default=9527)
    opts = parser.parse_args()
    main((opts.host,opts.port))
