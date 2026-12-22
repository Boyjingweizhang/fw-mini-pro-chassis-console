"""Run against an isolated vehicle_server demo. Uses only Python stdlib."""
import argparse
import json
import socket
import struct

HEADER = struct.Struct("!HBBBBHII")


def request(seq, cmd, **params):
    raw = json.dumps(dict(cmd=cmd, params=params), ensure_ascii=False).encode()
    return HEADER.pack(0x5643,1,1,1,0,0,seq,len(raw))+raw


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
    assert 0<n<=1048576
    obj = json.loads(exact(sock,n))
    if kind==2:
        assert obj["ok"], obj
        return obj["data"]
    return obj


def main(addr):
    with socket.create_connection(addr,3) as first, socket.create_connection(addr,3) as second:
        data = request(1,"system.get_status")
        first.sendall(data[:7])
        first.sendall(data[7:]+request(2,"system.echo",text="工控机"))
        status = receive(first,2,1)
        assert status["can_tx"] is False and status["mode"]=="monitor", status
        print("status",status)
        assert receive(first,2,2)=={"text":"工控机"}
        first.sendall(request(3,"demo.set_value",value=101)+request(4,"missing"))
        assert receive(first,7,3)["error"]=="INVALID_PARAM"
        assert receive(first,7,4)["error"]=="UNKNOWN_COMMAND"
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
    with socket.create_connection(addr,3) as sock:
        sock.sendall(HEADER.pack(0x5643,1,1,1,0,0,11,1048577))
        assert receive(sock,7,11)["error"]=="BAD_HEADER"
        assert sock.recv(1)==b""
    print("PASS: framing, echo, validation, exclusive control, expiry, timed completion, cleanup")


if __name__=="__main__":
    if not __debug__:
        raise SystemExit("Do not run with -O")
    parser = argparse.ArgumentParser()
    parser.add_argument("host",nargs="?",default="127.0.0.1")
    parser.add_argument("--port",type=int,default=9527)
    opts = parser.parse_args()
    main((opts.host,opts.port))
