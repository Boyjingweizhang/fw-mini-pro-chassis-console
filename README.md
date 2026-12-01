# FW-mini-pro 底盘 CAN 调试台

通过 PyQt5 面板监听底盘反馈、编排 D1D0 车体速度与 D2D0 虚拟轮动作，并记录 CAN 收发日志。D2D0 预设包含单圈、多圈平滑口字和直接起停的对比路线。

## Windows 启动

项目使用 Python 3.11。实车使用 PCAN-USB，需要先安装 PEAK 的 Windows 驱动。

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe chassis_console.py
```

首次运行可选择模拟底盘，连接后追加预设，核对步骤列表，再执行序列。实车日志保存在 `can_logs/`。口字路线以时间和速度控制行程，实际闭合误差需要测量。

## 命令行

```powershell
.\.venv\Scripts\python.exe chassis_probe.py selftest
.\.venv\Scripts\python.exe chassis_probe.py can monitor --interface pcan --channel PCAN_USBBUS1 --seconds 5
```

第二条命令只读监听 5 秒。`chassis_ui.py` 提供原有验证界面。
