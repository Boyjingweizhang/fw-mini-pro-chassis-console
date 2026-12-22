"""Local UI checks. All requests go to an in-memory mock."""
import os
import unittest
from unittest.mock import Mock

os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
from console import Console, W, style


class Commands(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = W.QApplication.instance() or W.QApplication([])
        style(cls.app)

    def setUp(self):
        self.w = w = Console()
        self.addCleanup(w.close)
        w.req = Mock()
        w.show()
        w.tabs.setCurrentIndex(1)
        field = dict(name="value",type="double",min=-1,max=1,default=0,title="数值")
        motion = dict(name="chassis.velocity",title="车体速度",modes=["continuous","timed"],
                      available=True,params=[dict(field,name=x) for x in ("vx","vy","wz")])
        items = [dict(name="chassis.get_control",title="控制状态",modes=["once"],available=True),
                 dict(motion,name="chassis.steering",title="转向",available=False,reason="车端只读"),
                 motion,dict(name="demo.set_value",title="模拟量写入",modes=["once","timed"],
                             available=True,params=[field])]
        w.handle("system.list_commands",dict(ok=True,data=dict(items=items)))

    def test_search_and_results(self):
        w = self.w
        self.assertTrue(w.duration.isHidden())
        w.run.click()
        w.req.assert_called_once_with("chassis.get_control")
        w.handle("chassis.get_control",dict(ok=True,data=dict(state="idle",estop=False)))
        self.assertEqual(w.reply.topLevelItem(0).text(1),"空闲")
        self.assertEqual(w.reply.topLevelItem(1).text(1),"否")
        w.search.setText("转向")
        self.assertFalse(w.run.isEnabled())
        self.assertIn("只读",w.hint.text())
        w.search.setText("chassis.velocity")
        self.assertTrue(w.run.isEnabled())
        w.req.assert_called_once()

    def test_steps(self):
        w = self.w
        w.commands.setCurrentIndex(3)
        w.mode.setCurrentIndex(1)
        w.append_btn.click()
        w.tools[1].click()
        w.duration.setValue(1200)
        w.replace_btn.click()
        w.tools[2].click()
        self.assertEqual([s["duration_ms"] for s in w.steps],[1200,2000])
        w.queue.selectRow(1)
        w.tools[0].click()
        self.assertEqual(w.duration.value(),2000)
        w.commands.setCurrentIndex(2)
        w.mode.setCurrentIndex(1)
        self.assertFalse(w.append_btn.isEnabled())
        w.steps.append(w.step())
        w.refresh_steps()
        self.assertFalse(w.play.isEnabled())
        w.req.assert_not_called()

    def test_motion(self):
        w = self.w
        w.commands.setCurrentIndex(2)
        w.mode.setCurrentIndex(1)
        w.append_btn.click()
        self.assertFalse(w.tools[1].isEnabled())
        w.play.click()
        w.handle("START",dict(ok=True,data=dict(action_id="test",refresh_ms=100)))
        self.assertIn("底盘",w.action_label.text())
        self.assertFalse(w.tools[4].isEnabled())
        w.stop_btn.click()
        w.handle("STOP",dict(ok=True,data=dict(step=1)))
        self.assertFalse(w.run.isEnabled())
        w.handle("@event",dict(event="motion.finished",action_id="test",reason="stopped"))
        self.assertTrue(w.run.isEnabled())

    def test_layout(self):
        w = self.w
        w.commands.setCurrentIndex(1)
        for width,height in [(2048,1160),(1366,720),(1024,680)]:
            w.resize(width,height)
            for _ in range(5):
                self.app.processEvents()
            self.assertLess(w.form_scroll.geometry().bottom(),w.run.y())
            self.assertLess(w.form_scroll.parentWidget().geometry().bottom(),w.workspace.y())
