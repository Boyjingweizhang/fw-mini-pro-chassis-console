# 车载服务与 PC 调试台开发计划

2026-12-22 ｜ [架构与原型迁移](ARCHITECTURE.md) · [协议草案](PROTOCOL.md) · [日常进度追踪](PROGRESS.md)

已落地 server/ 和 pc/，见 [交接指南](HANDOFF.md)。日常每次提交与验证记录维护在 [PROGRESS.md](PROGRESS.md)，本文件保留阶段计划与完整验收记录。以下勾选项按整项验收，不因部分功能实现而提前勾选。

## 第一阶段

- [x] **V0.1 服务与连接**。建立 CMake、Qt Core/Network 无界面服务、配置、日志、Python 测试客户端。构造同一组报文分别用 C++ 与 Python 编解码，测试中文长度、拆包、粘包、错误版本、超长帧和断线重连。通过条件为客户端连续查询状态，坏包不执行，重启后只监听。
- [x] **V0.2 注册与发现**。实现指令、主题、参数三个注册表和 PyQt 动态表单。增加一个模拟功能，仅更新服务端，重连验证新控件、单位、范围、默认值和禁用原因。绕过表单的越界请求由车端拒绝。
- [ ] **V0.3 只读底盘**。配置 SocketCAN 双通道，支持过滤和按需原始帧。回放日志并与 Python 解码逐字段对照。实体遥控下核对方向、轮角、轮速、计数、I/O、BCC 错误和反馈过期，服务不发运动帧。
- [ ] **V0.4 运动与保护**。完成认证、独占控制、D1D0、D2D0、D7D0、单次诊断、持续控制、更新与停车。模拟后上台架，记录 50 Hz 实际间隔。验证第二客户端争用、实体接管、急停、防撞、充电、掉线、过期续期及进程退出。反馈未知不得报告已停，恢复后不自启动。
- [ ] **V0.5 动作编排**。增加预转、S 型起停、定时动作、零速保持、释放、预设保存与逐步放行。复现直行、横移、倒行、反向横移的口字路线，记录切档时间、轮角偏差、停稳与闭合误差。中途停止后不得自动执行下一步。
- [ ] **V0.6 SV200**。接入串口、CAN、设备查询和六轴、GNSS、INS 数据。分别验证共用及独立总线、订阅频率、空导航报文、失锁与重连。断开 SV200 后仍可查看底盘，依赖失效数据的功能应禁用。
- [ ] **V0.7 综合交付**。完成 systemd 自启、状态面板、曲线、CSV 导出与日志回放。冷启动后仅用 PC 完成发现、调参、序列执行和异常测试。对照车端日志和 PC 导出检查序号、时标、缺样及退出原因。

## 验收记录

每次验收附上提交号、环境、配置、预期与实测差异及可复现步骤。大体积日志、现场坐标和凭据不直接入库。先模拟和回放，再台架验证，确认接管和停车能力后进行场地测试。

| 日期 | 版本 | 环境 | 结果与证据 | 下一步 |
|---|---|---|---|---|
| 2026-12-22 | 设计基线 | Python 原型审阅 | 已整理职责与接口，未验收新服务 | V0.1 状态查询往返 |
| 2026-12-22 | 0.2.0（84bd41e） | RK3588 Ubuntu 22.04.5 aarch64，Qt 5.15.3，GCC 11.4，CMake 3.22.1 | `cmake -S server -B build -DCMAKE_BUILD_TYPE=RelWithDebInfo && cmake --build build -j2` 编译链接成功、无警告；服务监听 127.0.0.1:9527；`python3 pc/check_server.py` PASS（成帧、回显、校验、互斥、续期过期、定时完成、清理）；`VEHICLE_TEST_HOST=127.0.0.1 python3 pc/test_console.py -v` 2/2 OK；vcan 模块不可用，未注入 can0 | 补齐 V0.1 配置/日志与异常帧回归 |
| 2026-12-22 | 0.2.0（V0.1，基于 ddb3d53） | 同上 | 补 JSON 配置文件（bind/port/can/log，命令行覆盖，非法配置退出码 2）与带时间戳文件/标准错误日志；`pc/check_server.py` 扩展后 PASS：UTF-16 256/257 边界与 emoji 代理对、parameter.set 越界/回读、订阅率必须为整数、连续 10 次状态查询序号配对、非法 JSON 不断连且坏包不执行、截断帧断线后重连、错误 magic/version/type/encoding/零长度/超长帧均返回 BAD_HEADER 并断开；`test_console.py -v` 2/2 OK；`--port 9531` 覆盖配置并监听 127.0.0.1:9531；重启后仅监听 127.0.0.1:9527；日志文件记录启动、连接/断开、动作结束和坏帧 | 开始 V0.2 注册与发现验收 |
| 2026-12-22 | 0.2.0（V0.2） | 同上 | 仅服务端新增发现示例：命令 `demo.preview`（double distance 0～10 m 默认 1、enum profile smooth/fast）、`device.get_status`、禁用命令 `demo.calibrate`（reason=未连接模拟标定设备）；新增 5 Hz 主题 `device.state`；命令描述补 reason=null、requires_control=false。`pc/check_server.py` PASS：描述字段完整、越界/缺参/非法枚举返回 INVALID_PARAM、禁用命令返回 UNAVAILABLE、device.state 订阅内容正确；`pc/test_console.py -v` 在真实服务与替身两种模式均 2/2 OK，离屏验证新增单位后缀、范围、默认值、枚举选项及禁用原因显示，重连后自动恢复 | 开始 V0.3 只读 SocketCAN 底盘监听 |
| 2026-12-22 | 0.2.0（SV200 CAN 只读接入，V0.3/V0.6 部分） | RK3588 板载 `can0`（底盘，500 kbit/s）+ 板载 `can1`（SV200，500 kbit/s），Ubuntu 22.04.5，Qt 5.15.3 | `server/sv200.cpp` 新增 SV200 SocketCAN 只读模块：内核过滤标准帧 `0x123`，500 ms gap 字节流重组，NMEA ASCII XOR 与 INSPVATZCB CRC32 校验，解析 GGA/RMC/GSA/GSV/INSPVAXA 与 INSPVATZCB（六轴、GNSS/INS 状态、age_ms/valid）。新增 `--sv200-can`/配置 `sv200_can`、命令 `sv200.get_status`、10 Hz 主题 `sv200.state`；`system.get_status` 增加 sv200/sv200_valid/sv200_can/sv200_error；PC 默认订阅 `sv200.state` 2 Hz。固定向量测试 `ctest` 1/1 通过（真实 can1 抓取 RMC + INSPVATZCB 296 字节帧、CRC、过期、坏 CRC、gap reset）。实机验证：`chassis_valid=true`、gear=1、vx=vy=wz=0、四轮与 IO valid；SV200 `online`、rx 递增、invalid=0、RMC status=V、msg_id=4609/payload=270、acc_z≈0.9964、checksum=frame/init0-xor0，与 Python 脚本解析一致；`pc/check_server.py` PASS；`pc/test_console.py -v` 真实服务与替身均 2/2 OK；`can0`/`can1` TX 计数均为 0（只读）。V0.3 仍缺按需原始帧与实体遥控方向/轮角对照；V0.6 仍缺串口、设备查询、失锁重连验收 | 补齐 V0.3 原始帧诊断与固定 CAN 错误注入回归；再推进 V0.6 串口/设备查询 |
| 2026-12-22 | 0.2.0（底盘控制第一阶段，V0.4 部分） | RK3588 Ubuntu 22.04.5，Qt 5.15.3；实车 can0/can1 只读接入；控制默认关闭 | 新增 `server/chassis_codec.*`（D1D0/D2D0/D7D0 编码、滚动计数、BCC）、`server/motion.*`（独立 50 Hz QThread 唯一运动输出、20 ms 目标周期/10 ms 最小间隔、500 ms 平滑起停、单动作独占、300 ms 租期、断链/过期/STOP/RELEASE 停车、反馈时效、档位/轮角监督、遥控优先不争发、急停/防撞/充电联锁、unlock/park/stop/pre_steer/velocity/steering/raw_can 与受控原始 ID 白名单）及 `server/chassis_tests.cpp`。新增 CLI `--chassis-tx`/`--allow-raw-can`、配置键 `chassis_tx`/`allow_raw_can`、主题 `chassis.control` 与命令 `chassis.get_control/unlock/park/stop/pre_steer/velocity/steering/raw_can`；PC 默认订阅 `chassis.control` 5 Hz。`ctest` 2/2 通过（codec 四组手册向量 + D7D0 下降沿向量、安全拒绝、租期过期停车、遥控接管零发送、急停降速确认、反馈丢失不报停、UPDATE 约束、D2D0 预对轮、D1D0 08 档轮向确认、unlock/park/pre_steer/raw_can）；`pc/check_server.py` 与 `pc/test_console.py -v` 真实服务/替身通过；开启 `--chassis-tx --allow-raw-can` 的独立实例仅做查询，`can0` TX 计数保持 0。默认只读/systemd 未开启写入；尚未进行实车运动台架验证 | 台架架空测试 D1D0/D2D0/D7D0 计数、最坏 20 ms 间隔与接管/急停/断链；再完善 V0.4 完整 STOP/RELEASE 授权语义与动作序列 |
| 2026-12-22 | 0.2.0（隔离网络默认监听调整） | RK3588 隔离局域网，PC 经 `192.168.1.101:9527` 连接 | 默认监听地址由 `127.0.0.1` 改为 `0.0.0.0`（`main.cpp` 默认值、`config.example.json` 及文档同步），仍可用 `--bind 127.0.0.1` 限制本机；编译无警告；默认启动后 `ss` 显示 `0.0.0.0:9527`，经 `192.168.1.101:9527` 查询 `system.get_status` 返回 `chassis_valid=true`、`sv200=online`；`pc/check_server.py` PASS；`pc/test_console.py -v` 真实服务与替身均 2/2 OK | 继续 V0.3 原始帧与错误注入回归 |
| 2026-12-22 | 0.2.0（PC 客户端绕过系统代理） | 同上 | PC 端日志 "The proxy type is invalid for this operation"：在 `pc/wire.py` 对 QTcpSocket 显式设置 `QNetworkProxy.NoProxy`，避免 Windows 系统代理拦截局域网 TCP；真实服务与替身 `test_console.py -v` 均 2/2 OK | PC 端更新 `pc/wire.py` 后重连验证 |
| 2026-12-22 | 0.2.0（systemd 开机自启） | RK3588 Ubuntu 22.04.5，systemd 249，can0/can1 实车只读接入 | 新增并安装 `qtcar-can0.service`、`qtcar-can1.service`（500 kbit/s、restart-ms 100 配置并 UP）和 `qtcar-server.service`（User=linaro，`--bind 0.0.0.0 --port 9527 --can can0 --sv200-can can1 --log /var/log/qtcar/vehicle_server.log`，Restart=always）。三个单元 `is-enabled` 均为 enabled、`is-active` 均为 active；监听 `0.0.0.0:9527`；经 `192.168.1.101:9527` 查询 `chassis_valid=true`、`sv200=online`（RMC V、INSPVATZCB checksum=frame/init0-xor0）；`pc/check_server.py` PASS；`systemctl restart qtcar-server` 后 MainPID 变化且端口恢复监听；日志写入 `/var/log/qtcar/vehicle_server.log` | 重启工控机后复核自启；继续 V0.3 原始帧与错误注入回归 |
| 2026-12-22 | 0.2.0（PC 默认订阅提升到上限） | RK3588 服务端实车 can0/can1；PC 离屏回归 | `pc/console.py` 抽出 `DEFAULT_HZ`，默认订阅改为 chassis.state 20 Hz、chassis.control 10 Hz、sv200.state 10 Hz、demo.state 20 Hz、system.status 5 Hz，并按服务端 max_hz 夹取；订阅成功后日志显示每个主题实际生效频率。实测服务端上限推送到客户端：chassis.state 18.6/s、sv200.state 9.6/s、chassis.control 9.8/s、system.status 5.0/s；SV200 物理源仍约 10 Hz。`python3 pc/test_console.py -v` 真实服务与替身、`QT_QPA_PLATFORM=offscreen python3 pc/test_dashboard.py -v`、`python3 pc/check_server.py` 均通过 | PC 端拉取后重连查看“订阅频率”页与底部已订阅日志；SV200 若仍低于 10 Hz 需继续查设备侧输出 |
| 2026-12-22 | 0.2.0（底盘 BMS/电机电流/故障反馈） | RK3588 实车 can0，500 kbit/s，只读 | `server/chassis.cpp` 扩展过滤并解析 E1/E2/E3/E4/EA：`battery`（电压/电流/剩余容量）、`battery_flags`（SOC、充电/加热、保护标志、最高/最低温度）、`drive_motor_current`、`steer_motor_current`（四轮电流与堵转）、`fault`（等级/部件/代码/寄存器）；全部沿用 BCC/DLC 与 150 ms 时效，坏帧移除对应样本。`chassis_tests` 新增真实帧固定向量（26.37 V/-1.10 A/16.40 Ah、SOC 85%/19 ℃、四轮转向电流、无故障、坏 BCC 与过期）并通过；独立端口实车查询 `battery`/`battery_flags` 等均 valid=true；`pc/check_server.py` PASS；systemd 只读服务已重启加载新版本 | 在 PC 总览页增加电池电压/SOC/温度/电流显示；后续按需接入 E8/E9 超声波等其余反馈帧 |
| 2026-12-23 | 0.2.0（4T4D 原地旋转控制修正） | RK3588 实车 can0；实体遥控释放（`io.remote=false`）、`estop=false`、轮速为 0；临时 `--chassis-tx` 实例操作，systemd 仍只读 | 修正 `server/motion.cpp`：`chassis.velocity` 在 4T4D 下 `wz_dps≠0` 时允许原地旋转，不再把底盘自动调整的轮角判为偏离；纯直行仍要求四轮 0°。新增 `chassis_tests` 中原地旋转固定向量并通过。实车发送 `wz=+10 °/s` 持续约 3 s（START/KEEPALIVE/STOP），CAN TX 219 帧、无错误、最大间隔 21 ms，`motion.finished reason=stopped`，前后 `body.wz=0`、档位回到 01；SV200 yaw 变化约 -19.4°（绝对值小于名义 30°，后续需标定/闭环） | 标定原地旋转角速度与 SV200 yaw 方向/比例；需要精确 30° 时考虑按 yaw 反馈停止 |
| 2026-12-23 | 0.2.0（原地旋转 90° 闭环验证） | 同上；SV200 yaw 有效、临时 `--chassis-tx` 实例，systemd 仍只读 | 实车 `chassis.velocity wz=+10 °/s` 连续运行，按 SV200 yaw 累计变化闭环在约 88° 请求 STOP；运行约 10.5 s，yaw 从 -101.03° 到 169.85°（累计 -89.11°），CAN TX 601 帧、errors=0、最大间隔 21 ms，`motion.finished reason=stopped`，停车后速度 0、档位回 01；确认 SV200 yaw 方向与底盘 +Z（逆时针）符号相反，静止时 yaw 稳定 | 需要精确 90° 时微调停止阈值；继续台架重复性验收 |
| 2026-12-23 | 0.2.0（原地旋转 180° 闭环验证） | 同上 | 实车 `chassis.velocity wz=+10 °/s`，按 SV200 yaw 累计约 179° 请求 STOP；运行约 20.2 s，yaw 从 169.52° 到 -9.93°（变化约 -179.45°），CAN TX 1073 帧、errors=0、最大间隔 23 ms，`motion.finished reason=stopped`，停车后速度 0、档位回 01；systemd 保持只读 | 继续台架重复性验收；按需要微调闭环停止阈值 |

## 后续方向

1. 验证轮速与 IMU 时间对齐、零偏和航向标定，独立测量直行 1 m、旋转 90° 和横移误差。
2. 加入 RTK 与 MID-360S，逐步评估航向初始化、定位降级、各运动方向净空与障碍停车。按需求决定 ROS2/Nav2 接入方式。
3. PC 规划路线，车端跟踪。用两条平行测线间隔 1 m 的任务检查正行、横移、倒行，保持车头方向。先记录采集事件，转场关闭采集，再核对编码器触发、实收道数和每道位置。
