# 开发进度追踪

最后更新：2026-12-23  
当前分支：`main`  
本次合入的远端提交：`cd81e15`<br>
当前环境：RK3588 Ubuntu 22.04.5 / Qt 5.15.3 / 底盘 `can0` 500 kbit/s / SV200 `can1` 500 kbit/s

本文档用于持续记录每次开发、联调、台架和验收进度。`docs/DEVELOPMENT.md` 保留阶段计划与较完整的验收记录，本文件作为日常进度看板：先看状态总览，再按日期追加变更记录。每次提交代码时同步更新本文件。

## 状态定义

| 状态 | 含义 |
|---|---|
| 未开始 | 尚未开发 |
| 进行中 | 正在开发或有未完成验证 |
| 待台架 | 代码/模拟测试完成，等待实车或台架安全验证 |
| 阻塞 | 因硬件、设备、安全前置或外部条件无法继续 |
| 已完成 | 代码、测试、文档和验收证据齐全 |

## 阶段状态总览

| 编号 | 阶段/任务 | 状态 | 当前证据或说明 | 下一步 |
|---|---|---|---|---|
| V0.1 | 服务与连接 | 已完成 | CMake/Qt 服务、配置日志、TCP v1 协议、`check_server.py` | 保持回归 |
| V0.2 | 注册与发现 | 已完成 | 命令/主题/参数注册表、PyQt 动态表单、发现示例与校验 | 保持回归 |
| V0.3 | 只读底盘 | 进行中 | `can0` 反馈解析：车体、转向、四轮、轴角、I/O、BMS、电机电流、故障；固定向量和实车只读已验证 | 补按需原始帧、错误注入、实体遥控方向/轮角对照 |
| V0.4 | 运动与保护 | 待台架 | D1D0/D2D0/D7D0 编解码、50 Hz 控制线程、互锁/租期/断链停车、受限原始帧和 `ctest` 已通过；默认只读，`can0` TX=0 | 架空车轮台架验证；补完整 STOP/RELEASE 语义与多步动作 |
| V0.5 | 动作编排 | 未开始 | 目前仅支持单步持续/定时动作 | 设计多步序列、预转、S 型起停、逐步放行与复现路线 |
| V0.6 | SV200 | 进行中 | `can1` 只读 CAN 解析 NMEA + INSPVATZCB；已输出导航模式与完整 GNSS 解类型中文说明；实测曾在 10 Hz/100 Hz 间变化 | 查清 10/100 Hz 输出差异；补串口/设备查询/失锁重连验收 |
| V0.7 | 综合交付 | 进行中 | systemd 三单元自启、PC 总览/曲线/CSV、默认订阅上限 | 冷启动全流程验收；重连、异常注入、日志/CSV 对账 |
| AUX-1 | PC 客户端代理绕过 | 已完成 | `pc/wire.py` 设置 `NoProxy`，真实服务与替身测试通过 | 保持回归 |
| AUX-2 | PC 订阅频率与界面适配 | 已完成 | `pc/console.py` 默认订阅提升到上限，`pc/dashboard.py` 分离底盘/SV200 显示 | PC 拉取后复核界面刷新 |
| AUX-3 | 底盘 BMS/故障状态 | 已完成（服务端） | `battery`/`battery_flags`/`drive_motor_current`/`steer_motor_current`/`fault` 已接入 `chassis.state` | PC 总览已接入，见 P-001 |
| NAV-1 | [自主导航第一阶段](DEVELOPMENT.md#自主导航第一阶段) | 未开始 | 已确定轨迹优先、航向容差和到点联合验收原则，实验指标待标定 | 按[项目现状](PROJECT_STATUS.md)先修复 SV200 解码，再开发高频记录与回放 |

## 待办队列

| 编号 | 优先级 | 任务 | 状态 | 前置条件/风险 | 验收标准 |
|---|---:|---|---|---|---|
| P-001 | 高 | PC 总览页显示电池电压、SOC、温度、电流和故障 | 已完成 | 服务端字段已具备 | 总览页数值与 `chassis.get_status` 一致，失效/过期显示 `—` |
| P-002 | 高 | 补 V0.3 原始帧导出与固定 CAN 错误注入回归 | 进行中 | 只读模式，不发送运动帧 | 坏 BCC、丢帧、过期、ID 过滤均有可复现测试 |
| P-003 | 高 | V0.4 架空车轮台架验证 | 待台架 | 实体遥控器、急停、防撞条、充电联锁确认；默认 systemd 保持只读 | 记录 20 ms 实际间隔、接管零争发、急停/断链停车确认、TX 计数证据 |
| P-004 | 中 | V0.4 完整 STOP/RELEASE 授权语义与多步动作 | 未开始 | 需先确定动作状态机语义 | 停止/释放/定时完成/过期原因可通过协议和日志区分 |
| P-005 | 中 | SV200 100 Hz 配置与 CAN 实测 10 Hz 差异排查 | 阻塞 | 需设备侧固件/配置说明或不同频率复测 | 明确参数作用通道或固件限速结论，留下抓包证据 |
| P-006 | 中 | V0.6 SV200 串口、设备查询、失锁重连 | 未开始 | 需设备串口权限/协议确认 | 断开/恢复后 valid/age 与错误状态正确，底盘仍可查看 |
| P-007 | 中 | V0.5 多步动作编排与预设保存/回放 | 未开始 | 依赖 V0.4 台架验证 | 中途停止不执行下一步，口字路线闭合误差有记录 |
| P-008 | 低 | V0.7 冷启动全流程验收 | 进行中 | 需冷重启工控机并确认网络 | 仅用 PC 完成发现、调参、序列执行、异常测试与日志对账 |
| P-009 | 高 | NAV-1 直线跟踪只读验证 | 未开始 | 对齐 RTK、INS 和轮式里程计时标及参考点 | 记录静态噪声，遥控前进、倒退、横移，回放核对横向误差、剩余距离及航向误差，导航不发运动帧 |
| P-010 | 高 | NAV-1 独立算法库与测试目标 | 未开始 | [新功能开发原则](ARCHITECTURE.md#新功能开发原则) | 无需启动服务即可构建和测试同一算法实现，仿真与回放可复现，影子模式不下发运动指令 |

## 开发记录

每次修改代码或完成一次验证后，在表头下方追加一行；同一天可有多行，按时间从新到旧排列。提交号使用 `git rev-parse --short HEAD` 的实际值，未提交时写 `未提交`，不要提前写计划提交号。

| 日期 | 提交 | 阶段/编号 | 结果摘要 | 验证证据 | 状态 | 剩余问题/下一步 |
|---|---|---|---|---|---|---|
| 2026-12-23 | `ab3591a` | V0.6 / P-001 | 服务端 SV200 增加导航模式/定位解文本与 has_nav（INSPVATZCB/INSPVAXA）、GGA quality_text、RMC status_text；PC 总览页显示导航模式、GNSS 解类型和底盘电池/SOC/温度/电流/保护/故障 | `ctest` 2/2、`test_dashboard`、`test_command_ui`、`test_sv200_can`、真实服务 `test_console` 均通过；实车页面显示电池 26.26 V/86%/12 ℃、无故障，SV200 当前显示初始化/不定位不定向 | 已完成 | 待 SV200 恢复定位后复核固定解/浮点解显示；继续 V0.6 串口与断链验收 |
| 2026-12-23 | 设计基线 e6a7af9 | NAV-1 / P-010 | 确定同仓库独立算法库、独立测试及分阶段验证原则 | [周期依据与测量方法](DEVELOPMENT.md#采样与控制周期) | 仅设计已确定 | 按 CAN ID 实测周期、抖动和数据龄期 |
| 2026-12-23 | 设计基线 8a74939 | NAV-1 | 确定直线跟踪优先、航向容差及段末位姿联合验收 | [开发原则](DEVELOPMENT.md#自主导航第一阶段) | 仅设计已确定 | P-009 只读验证，阈值待实测 |
| 2026-12-23 | `5285bf6`（验证） | V0.4 / P-003 | 重复实车绕中心逆时针旋转 180°：`wz=+10 °/s`，SV200 yaw 闭环 STOP | 运行约 20.2 s；累计 yaw 变化约 -180.18°，CAN TX 1088 帧、errors=0、最大间隔 21 ms；`motion.finished reason=stopped`，停车后速度 0、档位回 01；systemd 仍只读 | 已完成（约 180.2°） | 继续重复性/台架验收 |
| 2026-12-23 | `5285bf6`（验证） | V0.4 / P-003 | 实车绕中心逆时针旋转 180°：`wz=+10 °/s`，按 SV200 yaw 累计约 179° 闭环发送 STOP | 运行约 20.2 s；SV200 yaw 从 169.52° 到 -9.93°（变化约 -179.45°）；CAN TX 1073 帧、errors=0、最大间隔 23 ms；`motion.finished reason=stopped`，停车后速度 0、档位回 01；systemd 仍只读 | 已完成（约 179.5°） | 继续台架重复性验收；可按需要微调停止阈值 |
| 2026-12-23 | `5285bf6` | V0.4 / P-003 | 修正 4T4D 原地旋转控制：`wz_dps≠0` 时不要求轮角保持 0°；实车发送 `wz=+10 °/s` 约 3 s 并 STOP | `ctest` 2/2 通过（含原地旋转固定向量）；无实体遥控接管、无安全触发；CAN TX 219 帧、errors=0、最大间隔 21 ms；`motion.finished reason=stopped`，前后速度 0、档位回 01；SV200 yaw 变化约 -19.4° | 待台架/待标定 | 标定角速度与 SV200 yaw 方向/比例；精确 30° 需按 yaw 反馈闭环或调整时长 |
| 2026-12-22 | `bdddc10` | V0.3 / AUX-3 | 服务端解析 E1/E2/E3/E4/EA：`battery`、`battery_flags`、`drive_motor_current`、`steer_motor_current`、`fault`；坏 BCC 移除样本并计入 invalid | `ctest` 2/2 通过；`pc/check_server.py` PASS；systemd 重启后实车查询电压约 26.37 V、SOC 85%、温度 19 ℃、无故障；`can0`/`can1` TX=0 | 已完成 | PC 总览页显示电池/故障；补 E8/E9 等其余反馈帧（按需） |
| 2026-12-22 | `2522ade` | AUX-2 | PC 默认订阅提升：`chassis.state` 20 Hz、`chassis.control` 10 Hz、`sv200.state` 10 Hz、`demo.state` 20 Hz、`system.status` 5 Hz；订阅日志列出实际生效频率 | `test_console.py -v` 真实服务/替身、`test_dashboard.py -v`、`check_server.py` 均通过；实车测得服务端上限约 18.6/9.8/9.6/5.0 Hz | 已完成 | PC 拉取后重连确认日志与界面刷新 |
| 2026-12-22 | `797761a` | PC 界面 | 合并远端 PC 适配：新增 `pc/dashboard.py` 分离底盘与 SV200 遥测面板，调整 `pc/console.py` 屏幕适配 | `QT_QPA_PLATFORM=offscreen python3 pc/test_dashboard.py -v` 通过 | 已完成 | 继续在总览页扩展电池等新状态 |
| 2026-12-22 | `cd22a19` | V0.4 | 新增底盘控制第一阶段：D1D0/D2D0/D7D0 编解码、50 Hz 控制线程、租期/断链停车、互锁、`unlock/park/stop/pre_steer/velocity/steering/raw_can`、主题 `chassis.control` | `ctest` 2/2 通过；真实服务/替身 PC 测试通过；开启 `--chassis-tx` 仅做查询，`can0` TX=0 | 待台架 | 架空车轮台架验证后再考虑修改 systemd 启动参数；默认保持只读 |
| 2026-12-22 | `920357b` / `68b7bf6` | V0.7 / systemd | 新增 `qtcar-can0.service`、`qtcar-can1.service`、`qtcar-server.service`，开机自启并默认只读运行 | 三单元 enabled/active；监听 `0.0.0.0:9527`；`192.168.1.101:9527` 查询 `chassis_valid=true`、`sv200=online`；重启后端口恢复 | 已完成 | 冷启动复核与完整 V0.7 验收 |
| 2026-12-22 | `3074bec` / `be43c23` | AUX-1 | PC `wire.py` 设置 `QNetworkProxy.NoProxy`，修复 Windows 代理错误 | 真实服务与替身 `test_console.py -v` 通过 | 已完成 | 保持跨平台回归 |
| 2026-12-22 | `9c6a994` / `719dbb7` | V0.3 / V0.6 | SV200 CAN 只读解析：标准 ID `0x123`、字节流重组、GGA/RMC/GSA/GSV/INSPVAXA/INSPVATZCB、CRC/XOR 校验与 10 Hz `sv200.state` | `ctest` 通过；实车 15 s 采集：INSPVATZCB 10.000/s、原始帧 381.7/s、GGA/RMC≈1 Hz、无解析错误 | 进行中 | 串口与设备查询、失锁重连；确认 100 Hz 配置与 10 Hz CAN 输出差异 |
| 2026-12-22 | `86ea121` | V0.2 | 命令/主题/参数发现、模拟预览、禁用命令原因、5 Hz `device.state` | `check_server.py` PASS；`test_console.py -v` 真实/替身通过 | 已完成 | 保持回归 |
| 2026-12-22 | `fe180e4` | V0.1 | CMake/Qt 服务、配置文件、日志、TCP v1 成帧/校验/订阅/续期与异常帧测试 | `check_server.py` PASS；`test_console.py -v` 通过 | 已完成 | 保持回归 |

## 每次开发更新流程

1. 开发前从待办队列表确认任务编号，若没有编号先新增 `P-xxx`。
2. 完成代码后运行相关测试，在 `验证证据` 中记录**实际执行**的命令与结果，不把计划写成已验证。
3. 提交代码和文档，取得真实提交号：

```bash
git add <改动文件> docs/PROGRESS.md
git commit -m "feat(...): ..."
git rev-parse --short HEAD
```

4. 在“开发记录”表格顶部追加一行，并同步更新“阶段状态总览”和“待办队列”的状态。
5. 涉及安全边界、协议字段或验收结论变化时，同时更新 `docs/HANDOFF.md`、`docs/PROTOCOL.md` 和 `docs/DEVELOPMENT.md`。
6. 大体积 CAN 日志、现场坐标、设备凭据和完整原始报文不要直接提交；只记录路径、统计结果和可复现筛选命令。

## 追加记录模板

```markdown
| YYYY-MM-DD | `xxxxxxx` | V0.x / P-xxx | 本次完成了什么，改动哪些模块 | 执行的测试、实车/台架证据、指标数据 | 已完成/进行中/待台架/阻塞 | 剩余问题及下一步 |
```

需要展开说明时，在表格后补充小节：

```markdown
### YYYY-MM-DD · 任务名（`xxxxxxx`）

- 阶段/编号：
- 状态：
- 改动文件：
- 验证命令与结果：
- 实车/台架现象：
- 风险、边界与未完成项：
- 下一步动作：
```

## 常用回归命令

```bash
cmake --build build -j2
(cd build && ctest --output-on-failure)
python3 pc/check_server.py
python3 pc/test_console.py -v
VEHICLE_TEST_HOST=127.0.0.1 python3 pc/test_console.py -v
QT_QPA_PLATFORM=offscreen python3 pc/test_dashboard.py -v
python3 pc/test_sv200_can.py -v
```
