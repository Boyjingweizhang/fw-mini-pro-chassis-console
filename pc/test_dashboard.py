"""Offline tests for the two telemetry panels."""
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from console import Console, W, style
from dashboard import DASH


class DashboardTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = W.QApplication.instance() or W.QApplication([])
        style(cls.app)

    def setUp(self):
        self.win = Console()
        self.addCleanup(self.win.close)
        self.view = self.win.dashboard
        self.ch = self.view.panels["chassis.state"].cells
        self.nav = self.view.panels["sv200.state"].cells

    def test_independent_feedback(self):
        self.view.sample("chassis.state", dict(
            body=dict(valid=True, gear=1, vx_mps=0),
            io=dict(valid=True, estop=True),
            front=dict(valid=True, left_deg=52.12, right_deg=-52.13),
            LF=dict(valid=False, speed_mps=1), RF=dict(valid=True, pulses=0),
            battery=dict(valid=True, voltage_v=26.37, current_a=-1.1, remaining_ah=16.4, age_ms=20),
            battery_flags=dict(valid=True, soc_percent=85, max_temp_c=19, min_temp_c=18,
                               charging=False, heating=False, age_ms=20,
                               cell_overvoltage_protection=False, short_circuit_protection=False),
            fault=dict(valid=True, level=0, component=0, component_id=0, code=0, register=0, age_ms=20)))
        self.assertEqual(self.ch["gear"].text(), "驻车")
        self.assertEqual(self.ch["vx"].text(), "0.000")
        self.assertEqual(self.ch["estop"].property("tone"), "alarm")
        self.assertEqual(self.ch["LFangle"].text(), "52.12")
        self.assertEqual(self.ch["RFangle"].text(), "-52.13")
        self.assertEqual(self.ch["LFspeed"].text(), DASH)
        self.assertEqual(self.ch["RFpulses"].text(), "0")
        self.assertEqual(self.ch["batt_voltage"].text(), "26.37 V")
        self.assertEqual(self.ch["batt_soc"].text(), "85%")
        self.assertEqual(self.ch["batt_current"].text(), "-1.10 A")
        self.assertEqual(self.ch["batt_remaining"].text(), "16.40 Ah")
        self.assertEqual(self.ch["batt_tmax"].text(), "19.0 ℃")
        self.assertEqual(self.ch["batt_tmin"].text(), "18.0 ℃")
        self.assertEqual(self.ch["batt_charging"].text(), "未充电")
        self.assertEqual(self.ch["batt_protect"].text(), "正常")
        self.assertEqual(self.ch["fault_state"].text(), "无故障")
        self.view.sample("chassis.state", {})
        self.assertEqual(self.ch["estop"].text(), DASH)
        self.assertEqual(self.ch["estop"].property("tone"), "")
        self.assertEqual(self.ch["batt_voltage"].text(), DASH)
        self.assertEqual(self.ch["batt_soc"].text(), DASH)

    def test_position_and_timeout(self):
        ins = dict(valid=True, status=66, gnss_mode=4, lat=31, lon=114,
                   ins_mode=2, ins_mode_text="组合导航", gnss_mode_text="RTK固定解",
                   has_nav=True, yaw=123, ns=12, ns2=10, age_ms=20)
        self.view.sample("sv200.state", dict(ins=ins))
        self.assertEqual(self.nav["fix"].text(), "RTK固定解")
        self.assertEqual(self.nav["mode"].text(), "组合导航")
        self.assertEqual(self.nav["gnss_fix"].text(), "RTK固定解")
        self.assertEqual(self.nav["lat"].text(), "31.00000000°")
        self.assertEqual(self.nav["lon"].text(), "114.00000000°")
        self.assertEqual(self.nav["yaw"].text(), "123.00")
        # Invalid GGA must not hide the valid INSPVATZCB status/position.
        self.view.sample("sv200.state", dict(ins=ins, gga=dict(valid=True, quality=0, lat=0, lon=0)))
        self.assertEqual(self.nav["fix"].text(), "RTK固定解")
        self.assertEqual(self.nav["lat"].text(), "31.00000000°")
        # Fallback localization when server text fields are absent.
        ins2 = dict(valid=True, gnss_mode=5, lat=31, lon=114, ins_mode=2, yaw=123)
        self.view.sample("sv200.state", dict(ins=ins2))
        self.assertEqual(self.nav["fix"].text(), "RTK浮点解")
        self.assertEqual(self.nav["mode"].text(), "组合导航")
        self.assertEqual(self.nav["yaw"].text(), "123.00")
        self.view.seen["sv200.state"] -= 3
        self.view.expire()
        self.assertEqual(self.nav["yaw"].text(), DASH)
        self.assertEqual(self.nav["state"].text(), "数据超时")

    def test_widths(self):
        self.win.show()
        self.view.sample("sv200.state", dict(ins=dict(
            valid=True, type="INSPVATZCB", gnss_mode=4, ins_mode=2,
            lat=31.1, lon=114.1, gyro_x=-0.123, gyro_y=-0.222, gyro_z=-0.333)))
        for width,height,stack in [(2048,1160,False),(1366,720,False),(1024,680,True)]:
            self.win.resize(width,height)
            for _ in range(4):
                self.app.processEvents()
            self.assertEqual(self.view.stacked, stack)
            self.assertEqual(self.view.horizontalScrollBar().maximum(), 0)
            if width == 2048:
                self.assertEqual(self.view.verticalScrollBar().maximum(), 0)
