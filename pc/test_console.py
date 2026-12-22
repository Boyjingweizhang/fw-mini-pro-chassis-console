"""Offscreen PC test. Set VEHICLE_TEST_HOST to use a running Qt server."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import csv
import socketserver
import struct
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from PyQt5.QtTest import QTest
from console import Console, W
from wire import HEADER, MAX_BODY, frame, extract


class Fixture(socketserver.BaseRequestHandler):
    def handle(self):
        buf = bytearray()
        try:
            while chunk := self.request.recv(8192):
                buf.extend(chunk)
                for kind, seq, obj in extract(buf):
                    assert kind == 1
                    cmd, params = obj["cmd"], obj["params"]
                    field = dict(name="value", title="值", type="double", min=-100, max=100, default=1)
                    responses = {
                        "system.get_status": dict(host="fixture", arch="test", mode="monitor",
                            can="", can_error="", chassis_valid=False, sv200="not_implemented", uptime_ms=10),
                        "system.list_commands": dict(items=[
                            dict(name="demo.set_value", title="设置", modes=["once","continuous","timed"],
                                 available=True, params=[field], allow_update=True),
                            dict(name="system.echo", title="回显", available=True, modes=["once"],
                                 params=[dict(name="text",type="string",default="你好")]),
                            dict(name="demo.preview", title="模拟参数预览", available=True, modes=["once"],
                                 params=[dict(name="distance",title="模拟距离",type="double",unit="m",
                                              min=0,max=10,default=1),
                                         dict(name="profile",title="模拟模式",type="enum",
                                              options=["smooth","fast"],default="smooth")]),
                            dict(name="demo.calibrate", title="模拟标定", available=False,
                                 reason="未连接模拟标定设备", modes=["once"], params=[])]),
                        "system.list_topics": dict(items=[dict(name="demo.state",max_hz=20)]),
                        "system.list_parameters": dict(items=[dict(field,name="demo.scale",writable=True,
                                                                    value=getattr(self,"scale",1))]),
                        "START": dict(action_id="test", refresh_ms=100),
                        "KEEPALIVE": dict(step=1)
                    }
                    if cmd=="parameter.set":
                        self.scale=params["value"]
                    data = responses.get(cmd,params)
                    self.request.sendall(frame(2,seq,dict(ok=True,data=data))+
                        frame(3,1,dict(topic="demo.state",t_ms=int(time.monotonic()*1000),
                                       data=dict(value=1,scaled=getattr(self,"scale",1)))))
        except OSError:
            pass


class Tests(unittest.TestCase):
    def test_direct_vehicle_socket(self):
        from wire import N, Link
        app = W.QApplication.instance() or W.QApplication([])
        previous = N.QNetworkProxy.applicationProxy()
        try:
            proxy = N.QNetworkProxy(N.QNetworkProxy.HttpProxy, "127.0.0.1", 7897)
            N.QNetworkProxy.setApplicationProxy(proxy)
            link = Link()
            self.assertEqual(link.sock.proxy().type(), N.QNetworkProxy.NoProxy)
            self.assertEqual(N.QNetworkProxy.applicationProxy().type(), proxy.type())
        finally:
            N.QNetworkProxy.setApplicationProxy(previous)

    def test_wire(self):
        self.assertEqual(HEADER.size,16)
        data = frame(1,5,{"text":"车"})
        self.assertEqual(data[:8].hex(),"5643010101000000")
        for i in range(len(data)):
            buf = bytearray(data[:i])
            self.assertFalse(list(extract(buf)))
            buf.extend(data[i:]+data)
            self.assertEqual(list(extract(buf)),[(1,5,{"text":"车"})]*2)
            self.assertFalse(buf)
        for bad in [b"x"+data[1:],data[:12]+struct.pack("!I",MAX_BODY+1),data[:-1]+b"x"]:
            with self.assertRaises(ValueError):
                list(extract(bytearray(bad)))

    def test_gui(self):
        app = W.QApplication.instance() or W.QApplication([])
        host = os.environ.get("VEHICLE_TEST_HOST")
        port = int(os.environ.get("VEHICLE_TEST_PORT",9527))
        if not host:
            server = socketserver.ThreadingTCPServer(("127.0.0.1",0),Fixture)
            host,port = server.server_address
            threading.Thread(target=server.serve_forever,daemon=True).start()
            self.addCleanup(server.server_close)
            self.addCleanup(server.shutdown)
        w = Console()
        self.addCleanup(lambda app=app: w.close())
        w.show()
        w.host.setText(host)
        w.port.setValue(port)
        replies = []
        w.link.message.connect(lambda cmd,obj:replies.append((cmd,obj)))

        def until(predicate):
            end = time.monotonic()+5
            while not predicate() and time.monotonic()<end:
                QTest.qWait(10)
            self.assertTrue(predicate(),w.log.toPlainText())

        def select(name):
            i = next(i for i in range(w.commands.count()) if w.commands.itemData(i)["name"]==name)
            w.commands.setCurrentIndex(i)

        w.connect_btn.click()
        until(lambda: w.param_form.rowCount() and "demo.state.value" in w.nodes)
        if "sv200.state" in w.topics:
            until(lambda: any(name.startswith("sv200.state.") for name in w.nodes))
        select("system.echo")
        w.form.itemAt(0,1).widget().setText("测试 TCP")
        w.run.click()
        until(lambda:any(c=="system.echo" and o["data"]["text"]=="测试 TCP" for c,o in replies))
        select("demo.preview")
        distance = w.form.itemAt(0,1).widget()
        profile = w.form.itemAt(1,1).widget()
        self.assertIsInstance(distance, W.QDoubleSpinBox)
        self.assertEqual(distance.suffix(), " m")
        self.assertEqual((distance.minimum(), distance.maximum(), distance.value()), (0, 10, 1))
        self.assertIsInstance(profile, W.QComboBox)
        self.assertEqual([profile.itemText(i) for i in range(profile.count())], ["smooth", "fast"])
        select("demo.calibrate")
        self.assertFalse(w.run.isEnabled())
        self.assertIn("未连接模拟标定设备",
                      [x.text() for x in w.form.parentWidget().findChildren(W.QLabel)])
        w.param_form.itemAt(0,1).layout().itemAt(0).widget().setValue(2.5)
        w.param_form.itemAt(0,1).layout().itemAt(1).widget().click()
        until(lambda:any(c=="system.list_parameters" and o["data"]["items"][0]["value"]==2.5
                         for c,o in replies))
        select("demo.set_value")
        w.fields.setCurrentText("demo.state.value")
        w.run.click()
        until(lambda:any(c=="demo.set_value" and o["ok"] for c,o in replies))
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp)/"steps.json")
            record = str(Path(tmp)/"data.csv")
            with patch.object(W.QFileDialog,"getSaveFileName",return_value=(record,"")):
                w.csv_btn.click()
            w.mode.setCurrentIndex(w.mode.findData("continuous"))
            w.run.click()
            until(lambda:any(c=="KEEPALIVE" and o["ok"] for c,o in replies))
            w.form.itemAt(0,1).widget().setValue(4)
            w.update_btn.click()
            until(lambda:any(c=="UPDATE" and o["ok"] for c,o in replies))
            w.stop_btn.click()
            until(lambda:any(c=="STOP" and o["ok"] for c,o in replies))
            w.csv_btn.click()
            with open(record,encoding="utf-8-sig") as f:
                self.assertGreater(len(list(csv.reader(f))),1)
            self.assertTrue(w.plot.values)
            w.mode.setCurrentIndex(w.mode.findData("timed"))
            w.append_btn.click()
            w.append_btn.click()
            with patch.object(W.QFileDialog,"getSaveFileName",return_value=(path,"")):
                w.save()
            w.steps.clear()
            with patch.object(W.QFileDialog,"getOpenFileName",return_value=(path,"")):
                w.load()
            self.assertEqual(len(w.steps),2)
            w.play.click()
            until(lambda:bool(w.action))
            w.release.click()
            until(lambda:any(c=="RELEASE" and o["ok"] for c,o in replies))
        w.connect_btn.click()
        self.assertFalse(w.keep.isActive())
        self.assertFalse(w.nodes)
        w.connect_btn.click()
        until(lambda:bool(w.specs))
        self.assertFalse(w.action)
        w.close()
        app.processEvents()


if __name__ == "__main__":
    unittest.main()
