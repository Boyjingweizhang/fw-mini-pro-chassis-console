# 车载控制服务开发交接

从仓库根目录执行命令。先读本页和 [当前协议](PROTOCOL.md)，再看 [架构](ARCHITECTURE.md) 与 [验收清单](DEVELOPMENT.md)。本次交付的是 Qt 框架和配套 PC 调试台。Windows 已运行 Python 模拟测试，工控机尚未编译，版本号 0.2.0 仅标记框架接口，V0.1～V0.3 仍须逐项验收。

新增功能先遵照[新功能开发原则](ARCHITECTURE.md#新功能开发原则)。算法库和独立测试程序与车载服务在同一工程内维护，共用算法实现。开发或修改导航功能时，另遵照[自主导航第一阶段](DEVELOPMENT.md#自主导航第一阶段)。直线跟踪优先，行驶中允许有限航向偏差，段末停稳后联合检查位置和航向。实验阈值待标定，开发与验收进度见[进度看板](PROGRESS.md)。

## 1. 首次启动

目标 RK3588，Ubuntu 22.04.5 aarch64，GCC 11.4，CMake 3.22，Qt 5.15.3。只链接 Core、Network，不需要 X11、SQLite、Qt SerialBus 或 Qt 6。CMake 可选择 Qt 6 或 Qt 5。先用无硬件模式。

```bash
git status -sb
/usr/bin/qmake -v
cmake -S server -B build -DCMAKE_BUILD_TYPE=RelWithDebInfo
cmake --build build -j2
./build/vehicle_server
```

服务默认监听 `0.0.0.0:9527`（隔离联调网络，PC 可直接连接工控机 IP；需要限制本机访问时用 `--bind 127.0.0.1`）。另开工控机终端，在同一仓库执行以下命令。测试会更改内存模拟值，请使用独立测试实例，不要同时让其他客户端运行动作。

可选 JSON 配置文件支持 `bind`、`port`、`can`、`sv200_can`、`chassis_tx`、`allow_raw_can`、`log` 键，命令行显式传入的 `--bind/--port/--can/--sv200-can/--chassis-tx/--allow-raw-can/--log` 优先。`can` 为底盘接口，`sv200_can` 为 SV200 接口，两者可独立留空；底盘写入默认关闭。格式错误或取值非法时进程以退出码 2 拒绝启动。不指定 `--log` 时日志写到标准错误；指定后同时追加到文件（含时间戳、级别、客户端连接/断开、动作结束和坏帧原因）。示例：

```bash
cp server/config.example.json local_config.json   # 根目录新文件已被 .gitignore 忽略
./build/vehicle_server --config local_config.json --log /tmp/vehicle_server.log
./build/vehicle_server --can can0 --sv200-can can1 --log /tmp/vehicle_server.log
```

```bash
python3 pc/check_server.py
VEHICLE_TEST_HOST=127.0.0.1 python3 pc/test_console.py -v
```

第一个脚本使用标准库检查真实 TCP 服务、中文、非法参数、双客户端、续期过期、定时完成、断开清理和超长帧。第二个测试使用 PyQt5 离屏操作界面并连接真实服务。端口改为 9530 时分别加 --port 9530 和设置 VEHICLE_TEST_PORT=9530。不要用 python -O 跳过断言。

### PC 连接

当前服务没有认证与加密，默认 `0.0.0.0:9527` 仅适用于隔离联调网络，切勿对公网开放。若需跨非隔离网络使用，启动时加 `--bind 127.0.0.1` 保留回环监听并通过 SSH 转发。把下面主机名换成工控机 IP，窗口保持运行。

```powershell
ssh -N -L 127.0.0.1:19527:127.0.0.1:9527 linaro@RK3588_IP
```

另开 PC 终端，已安装 PyQt5 可跳过安装。调试台不依赖 python-can。使用 SSH 时连接 127.0.0.1 端口 19527。

```powershell
python -m pip install PyQt5==5.15.11
python pc/test_console.py -v
python pc/console.py
```

未设置 VEHICLE_TEST_HOST 时，测试临时启动 Python TCP 替身，只验证 PC，不验证 C++。仓库根部 chassis_console.py 是旧原型，与新帧格式不兼容。

### 开机自启（systemd）

仓库 `server/` 提供三个单元，登录/重启后自动配置 CAN 接口并拉起服务：

- `qtcar-can0.service`：`can0` 配置为 500 kbit/s、`restart-ms 100` 并 UP（底盘）
- `qtcar-can1.service`：`can1` 配置为 500 kbit/s、`restart-ms 100` 并 UP（SV200）
- `qtcar-server.service`：以 `linaro` 运行 `vehicle_server --bind 0.0.0.0 --port 9527 --can can0 --sv200-can can1 --log /var/log/qtcar/vehicle_server.log`，`Restart=always`、`RestartSec=2`

安装或更新（先停掉手动启动的同进程，避免端口占用）：

```bash
sudo cp server/qtcar-can0.service server/qtcar-can1.service server/qtcar-server.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now qtcar-can0.service qtcar-can1.service qtcar-server.service
systemctl status qtcar-can0.service qtcar-can1.service qtcar-server.service --no-pager
journalctl -u qtcar-server.service -f
tail -f /var/log/qtcar/vehicle_server.log
```

## 2. PC 操作验收

1. 连接后看顶部主机、架构、运行时间和 CAN 状态。未指定 CAN 时反馈未知是预期结果。选择 system.echo 输入中文，单次执行，到应答详情核对原文。
2. 选 demo.set_value。实时监测选择 demo.state.value。单次写入后观察值，再切持续模式。点执行后改变数字，确认仅点更新参数才改变车端输出。切参数页写 demo.scale，查看 demo.state.scaled。
3. 停止后切到定时模式，追加两个不同数值的步骤，保存 JSON，删除后重新载入，运行序列。PC 只提交一次并定期续期。动作运行中点击停止，确认后续步骤不继续。模拟 STOP 与 RELEASE 均清零，不能据此推断实车已停。
4. 订阅频率页设置 0 取消主题，点“应用订阅”后底部日志会列出当前生效的主题和频率。默认订阅为 chassis.state 20 Hz、chassis.control 10 Hz、sv200.state 10 Hz、demo.state 20 Hz、system.status 5 Hz（不超过服务端 max_hz）；重新发现会恢复这些默认值。CSV 记录的是 PC 收到的订阅样本，含 PC Unix 时间、服务单调毫秒、主题和 JSON，不能当成全速 CAN 日志。断开会关闭 CSV、清空遥测和撤销续期，重连不会自动执行预设。
5. 若命令为空，先看底部日志和协议版本，确认对端运行的是 vehicle_server。未收到应答超过 5 秒时 PC 关闭连接。界面卡顿也可能导致模拟续期失效。

## 3. 只读 CAN 联调

先退出旧服务。若已有 vcan0，优先在虚拟总线上验证。没有 vcan 时可先跳过，不要在真实总线上注入伪造反馈。

```bash
./build/vehicle_server --can vcan0
```

另一个终端只对 vcan0 发送测试向量。以下车体帧由原型 chassis_probe.encode 生成，预期 gear=6、vx_mps=0.125、vy_mps=0、wz_dps=-2.5、counter=3。I/O 帧全零。重复发送便于 PC 观察。

```bash
for i in $(seq 1 100); do
  cansend vcan0 18C4D1EF#D60760F00F00307E
  cansend vcan0 18C4DAEF#0000000000000000
  sleep 0.05
done
```

停止注入后，车体和 I/O 超过 150 ms 应变为无效，不能解释成速度为零。把虚拟车体帧最后一个字节改为 7F，检查 invalid 增加。150 ms 是原型观测门限，age_ms 从软件读帧算起，未引入内核采集时间。

实车只读阶段先确认接口名、UP、实际比特率和错误计数，再启动服务。程序不会重配接口，会为底盘和 SV200 各打开一个只读 SocketCAN 通道（`--can` 与 `--sv200-can`，也可同时指向同一通道）。检查 chassis.state、chassis.get_status、sv200.state、sv200.get_status，对照独立 candump。若接口启动失败，修复接口后重启进程。

```bash
ip -details -statistics link show can0
ip -details -statistics link show can1
./build/vehicle_server --can can0 --sv200-can can1
```

- 底盘通道：过滤扩展帧反馈 ID（D1/D2/D6～DA/DC/DD/E1/E2/E3/E4/EA），校验 BCC、DLC 和 150 ms 时效，输出 body、steer、四轮、前后轴、io、battery、battery_flags、drive_motor_current、steer_motor_current 和 fault。电池 E1/E2 为只读 BMS 反馈（约 10 Hz）；坏 BCC 会移除对应样本并计入 invalid。
- SV200 通道：内核过滤标准帧 `0x123`（默认 500 kbit/s），按 500 ms gap 重组字节流，解析 NMEA ASCII（XOR 校验，GGA/RMC/GSA/GSV/INSPVAXA）和二进制 INSPVATZCB（CRC32 校验）。输出 rmc、gga、gsa、gsv、inspvaxa 和 ins（含六轴、GNSS/INS 状态、有效性与 age_ms），并附带 `ins_mode_text`（初始化/卫导/纯GNSS/组合导航/纯惯导）、`gnss_mode_text`（不定位不定向/单点/伪距差分/组合推算/RTK固定解/RTK浮点解等）、`has_nav`，GGA `quality_text` 与 RMC `status_text`；由 `sv200.state` 主题（默认 10 Hz）和 `sv200.get_status` 命令提供。`system.get_status` 增加 sv200、sv200_valid、sv200_can、sv200_error。任一段超过 2 s 未更新时对应 valid=false。PC 总览页同时显示导航模式、定位解、电池电压/SOC/温度/电流、保护与故障状态。当前不含 SV200 串口、原始帧导出或设备配置。底盘写入仅在显式 `--chassis-tx` 时开放，见下节。

独立的 SV200 监测脚本（只接收，不发送 CAN 帧）：

```bash
python3 pc/sv200_can.py --interface socketcan --channel can1 --seconds 10
python3 pc/sv200_monitor.py --channel can1 --seconds 10   # 每秒摘要，接口掉线自动重连
```

valid 仅表示近期收到合法车体及 I/O 反馈或 SV200 报文，不能代表可行驶或已定位。各轮和前后轴另外检查各自有效性；GNSS 未定位时 RMC status=V、GSV visible=0、INS 坐标为零属于正常现象。

### 底盘控制（第一阶段，默认只读）

底盘写入默认关闭，避免误发运动帧。启动参数加 `--chassis-tx`（或配置 `"chassis_tx": true`）才启用 `ChassisControl` 50 Hz 控制线程和以下指令；`--allow-raw-can`（配置 `"allow_raw_can": true`）额外开放受限原始帧。当前 systemd 单元未开启写入，必须在架空车轮、确认实体遥控器与急停在位并完成台架验证后才考虑加参数。

| 指令 | 说明 |
|---|---|
| `chassis.get_status` / `chassis.get_control` | 底盘只读快照 / 控制状态、安全联锁、租期、TX 帧数与间隔 |
| `chassis.unlock` | 安全停车解锁：在满足停稳且无遥控/急停/防撞/充电时，保持其他 I/O 位并发送 4 帧 D7D0 解锁下降沿（约 20 ms 间隔） |
| `chassis.park` | 发送 D1D0 01 档零速，直到反馈确认档位 01 且停稳 200 ms |
| `chassis.stop` | 请求平稳停车（500 ms 平滑降速到零，确认停稳后停止发送） |
| `chassis.pre_steer` | D2D0 零速预转向：`gear` 为 `4t4d`(05) 或 `crab`(07)，`angle_deg` 为 -90～90，直到轮角/档位反馈确认 |
| `chassis.velocity` | D1D0 车体速度：`vx_mps`、`vy_mps`、`wz_dps`（限制 ±0.3 m/s、±30 °/s；`vy` 与 `wz` 不可同时非零）；必须经持续/定时动作 START 下发 |
| `chassis.steering` | D2D0 虚拟轮：`gear`、`speed_mps`、`angle_deg`；必须经持续/定时动作 START 下发 |
| `chassis.raw_can` | 仅在启用 `--allow-raw-can` 且空闲、停稳、反馈新鲜、无安全触发时发送单帧，ID 仅限 `18C4D1D0/18C4D2D0/18C4D7D0`，数据必须是 16 位十六进制（8 字节原样） |

- 动作：`chassis.velocity` / `chassis.steering` 支持 PC 界面的持续或定时模式；START 返回 `refresh_ms=100`，PC 每 100 ms 续期，300 ms 未续期或断链自动进入停车。同一时刻只允许一个底盘动作或一次性作业，重复 START 返回 BUSY。支持单步 UPDATE（不得改变档位/轮向/家族）。`chassis.velocity` 的 4T4D 纯直行（`wz_dps=0`）仍要求四轮预对齐 0°；带 `wz_dps≠0` 的绕中心旋转由底盘控制器调整轮角，运行中不把轮角变化判为偏离。
- 安全联锁：发送和保持期间每个周期检查车体、I/O、四轮、前后轴反馈新鲜；反馈缺失/过期、档位或轮角偏离、实体遥控接管、急停、防撞条或充电状态触发时，立即按策略停止输出；遥控接管时**不争发**任何帧。请求工况必须停稳；D1D0 06 档需四轮 0°±2°，D1D0 08 档和 D2D0 先在零速阶段切档/对轮并确认（08 非零向量后 3 s 内确认轮向）。
- 发送周期 20 ms（最小间隔 10 ms，单调时钟调度，不追发），每个控制帧独立 4 bit 滚动计数与 BCC；状态经 `chassis.control` 主题（默认 10 Hz）和 `chassis.get_control` 输出。
- 已知边界：默认 500 ms 平滑起停，尚未接入定时动作的预转/停稳分离、完整动作序列表、STOP 保持授权/RELEASE 等待确认的完整 V0.4 语义以及 S 型路线编排；实车运动控制尚未经过上车验证，禁止直接用于实车场地测试。模拟/固定向量回归见 `ctest` 的 `chassis_tests`。

## 4. 给接手开发者的任务书

先在目标机建立绿色测试基线。每次接一个模块，更新测试、协议和开发计划，提交时记录环境及实测结果。仓库根 .gitignore 采用白名单，新增目录务必用 git status -uall 确认。不要提交 build、原始现场日志、凭据或本地绝对路径。

| 文件 | 改动入口 |
|---|---|
| server/main.cpp | 启动、命令行配置、监听与只读采集定时器 |
| server/service.h、modules.cpp | 服务共享状态、注册描述、一次性命令、模拟动作 |
| server/session.cpp | 每连接分帧、参数验证、订阅与事件调度 |
| server/chassis.cpp | Linux SocketCAN 底盘收帧/发帧、BCC 和物理量换算 |
| server/chassis_codec.*、motion.*、chassis_tests.cpp | 底盘 D1D0/D2D0/D7D0 编解码、50 Hz 控制线程、安全联锁与固定向量/模拟状态测试 |
| server/sv200.cpp、sv200_tests.cpp | SV200 SocketCAN 只读收帧、字节流重组、NMEA/INSPVATZCB 解析与固定向量测试 |
| pc/wire.py | v1 编解码、请求配对、连接异常和积压处理 |
| pc/sv200_can.py、sv200_monitor.py | SV200 独立只读监测脚本与掉线重连监控 |
| pc/console.py | 动态表单、订阅、动作、预设与导出 |
| pc/test_console.py、check_server.py | PC 替身回归和真实服务验收 |

### 第一个扩展示例

在 Service 构造函数中增加无参数查询和主题，函数返回 Json 快照，不做阻塞 I/O。

```cpp
add("device.get_status", "设备状态", {}, [](Session &, const Json &) {
    return ok({{"valid", false}, {"reason", "not_connected"}});
});
topics.insert("device.state", Topic{5, [] {
    return Json{{"valid", false}, {"reason", "not_connected"}};
}});
```

重编译后重新发现，确认命令和主题出现。新主题默认 0 Hz，手动启用。一次性参数支持 int、double、bool、string 和 enum。数字需声明 min、max、default，枚举需 options。暂未支持任意复杂表单。新参数需同步扩展 parameter.set 的校验和回读，现阶段只有 demo.scale。新持续动作另需实现强类型分派与授权，不能只添加 modes。

### 实施顺序和边界

1. 完成 V0.1～V0.3。补配置文件、日志、设备健康和会话权限。为 CAN 编写固定向量回归，覆盖负数、计数回绕、错误 DLC、校验、断线、过期及恢复。将当前单通道轮询扩为每接口一个入口，限定处理预算，记录内核时间戳、溢出与丢帧。
2. 接 SV200 时按物理设备建一个模块，共线时复用同一 CAN 入口，区分标准和扩展帧。串口另链 Qt SerialPort。分别维护 IMU、GNSS、INS 的时间、有效性和频率。先用录制报文验证。确认本地新版原型与协议来源，仓库当前不包含新版 sv200_imu.py。
3. 实车写入前实现会话认证、控制权互斥、请求去重、更新序号、过期拒绝、独立停机路径和故障状态机。模拟实现不含这些完整保护。禁止把 Session::control 直接接到 CAN。持续动作续期与普通心跳分开，断链、接管、急停和重启后旧目标失效。实车 STOP 与 RELEASE 必须按架构分开，PC 也需处理保持授权、反馈未知和停止确认。
4. 独立 C++ 周期线程持有唯一运动输出。先对照 chassis_probe.py 测 D1D0、D2D0、D7D0 的计数、量化和 BCC，再测 20 ms 目标周期和最坏间隔。不要在网络回调内 sleep 或等待停稳。验证实体接管、急停、断电、进程退出和 CAN 断开后底盘行为，记录证据后再上车。
5. 加入对轮、平滑起停、停稳和手动放行。用独立地面参考测口字闭合误差。距离闭环、导航、雷达联动留到后续阶段。

完成定义见 [开发计划](DEVELOPMENT.md)。每次交接列出实测通过、未测、失败及下一条可复现命令。
