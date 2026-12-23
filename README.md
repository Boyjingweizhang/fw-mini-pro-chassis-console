# FW-mini-pro 底盘 CAN 调试台

## SV200 独立 CAN 监听与离线解析

脚本直接读适配器，不经过 Qt 服务。实时接收和 PCAN Trace 回放需安装 python-can，candump -L 文本回放只用标准库。在仓库根目录按需要选择一条运行。

```bash
python pc/sv200_can.py --interface pcan --channel PCAN_USBBUS1 --bitrate 500000 --seconds 30 --raw sample.log --out sample.jsonl
python3 pc/sv200_can.py --interface socketcan --channel can0 --only GGA INSPVATZCB
python pc/sv200_can.py --read sample.log
python pc/sv200_can.py --read capture.trc --only GSA GSV RMC
python pc/test_sv200_can.py -v
```

默认按本地原型监听标准 ID 0x123，可用 --id 修改。SocketCAN 速率由系统预先配置。每次只回放一条总线。--raw 与 --out 只新建文件，--only 只限制终端打印。日志可能包含定位信息，勿提交到公共仓库。

输出每行一条完整消息或一页 GSV。rx_s 是最后一片的接收时间。空字段保留 null，定位状态由 quality、RMC status、ins_mode 和 gnss_mode 判断。GSV 按星座和信号分组，complete=true 才附完整列表。相同头且无 system 的多条 GSA 逐条输出，snapshot 只保留同键最新一条。时间戳须使用同一时基。未接入十进制 800～814 的另一套 CAN 格式。

INSPVATZCB 按《SV200-INS 数据接口协议》表 6-6、6-7 的小端布局解析。固件消息 ID 和 CRC 参数待实测。默认尝试整包或载荷的两种 CRC32，失败计 bad_crc。可用 --msg-id 限定 ID。--allow-unverified 仅用于分析疑似报文，UNVERIFIED 不入快照。勿将诊断输出直接用于控制。

## 车载服务与 PC 调试台（新工程）

先看 [开发交接与运行指南](docs/HANDOFF.md)。当前版本默认提供只读底盘/SV200 状态和内存模拟动作；底盘写入默认关闭，必须显式 `--chassis-tx` 才会发送控制帧。现有 Python 原型保留独立运行。

工控机在仓库根目录运行以下命令，默认监听 `0.0.0.0:9527`（面向隔离联调网络；可用 `--bind 127.0.0.1` 限制为仅本机）。

```bash
cmake -S server -B build
cmake --build build -j2
./build/vehicle_server
```

接入实车只读通道时运行 `./build/vehicle_server --can can0 --sv200-can can1`（`sv200_can` 也可写入 JSON 配置）。第二个终端运行 `python3 pc/check_server.py`。Windows 安装 PyQt5 后运行 `python pc/console.py`。远程连接见指南的 SSH 转发示例。SV200 独立只读监测见 `pc/sv200_can.py` 与 `pc/sv200_monitor.py`。开机自启单元见 `server/qtcar-can0.service`、`server/qtcar-can1.service`、`server/qtcar-server.service`，安装步骤见 `docs/HANDOFF.md`。

底盘写入默认关闭（只读监测）；经台架安全验证后可用 `--chassis-tx`（配置 `chassis_tx`）开启 `chassis.unlock/park/stop/velocity/steering/pre_steer` 等控制指令，受限原始帧另需 `--allow-raw-can`（配置 `allow_raw_can`）。默认 systemd 单元保持只读，安全要求与操作步骤见 `docs/HANDOFF.md`。

## 原 Python 验证工具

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

## 开发记录与架构

- [开发进度追踪](docs/PROGRESS.md) 日常进度看板：维护阶段状态、待办队列，并按下表格式追加每次提交、验证证据和下一步。
- [开发进度](docs/开发进度.html) 按功能编号记录状态、验收依据和更新日期。本地打开页面编辑后，点击“导出更新后的 HTML”，用导出文件覆盖 `docs/开发进度.html`，再提交到 Git。
- [导航车系统架构与功能树](docs/导航车系统架构与功能树.html) 记录系统模块及接口。修改仓库内的同名文件，可在 GitHub 文件页的 History 中查看历次修订。

在仓库目录运行 `python check_docs.py`，可比较项目原件和 `docs/` 副本，并查看两份文档是否有暂存或未暂存的修改。默认从仓库上一级寻找原件，也可用 `--source-root "项目目录"` 指定。工具只读，忽略 UTF-8 BOM 和换行符差异。退出码 0 表示内容一致且 Git 工作区中的这两份文档干净，1 表示发现差异或待提交修改，2 表示文件缺失或检查失败。


## 车载控制服务开发文档

- [系统架构设计](docs/ARCHITECTURE.md)
- [新功能开发原则 · 独立算法库、测试与实车验证](docs/ARCHITECTURE.md#新功能开发原则)
- [通信协议设计](docs/PROTOCOL.md)
- [开发计划与验收记录](docs/DEVELOPMENT.md)
- [自主导航第一阶段 · 直线跟踪、航向约束与到点验收](docs/DEVELOPMENT.md#自主导航第一阶段)
- [开发进度追踪](docs/PROGRESS.md)
