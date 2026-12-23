# PC 与车端接口草案

## 当前实现（联调优先使用）

车端与 pc/wire.py 使用下述 16 字节头，版本 1，仅支持 JSON。每个请求都包含 cmd 与对象 params，空参也传 {}。应答类型 2 返回 ok=true 和对象 data，类型 7 返回 ok=false 和字符串 error。按帧头 Sequence 匹配，状态与事件使用独立序号。30 秒未收完整请求断开，PC 每 2 秒查询状态。以下是当前命令，后文含后续设计，尤其是 START 格式和停车语义尚有差异。

| 命令 | params / 结果 |
|---|---|
| system.get_status、chassis.get_status、sv200.get_status | 空参，分别返回系统、底盘快照、SV200 快照。系统快照含 mode(monitor/control)、can_tx、chassis_valid/can_error/chassis_control、sv200(not_configured/waiting/online/stale/error)/sv200_valid/sv200_can/sv200_error；底盘快照含 channel/bound/error/rx/invalid/valid/tx/tx_errors 与 body/steer/四轮/front/rear/io/battery/battery_flags/drive_motor_current/steer_motor_current/fault 及其 valid/age_ms；battery(E1) 含 voltage_v/current_a/remaining_ah，battery_flags(E2) 含 soc_percent/charging/heating/各保护位/max_temp_c/min_temp_c，drive_motor_current(E3)/steer_motor_current(E4) 含四轮电流与堵转标志，fault(EA) 含 level/component/component_id/code/register；SV200 快照含 channel/bound/error/rx/invalid/valid/age_ms/buffer_bytes/stats 与 rmc/gga/gsa/gsv/inspvaxa/ins 及各自 valid/age_ms；ins/inspvaxa 额外给出 ins_mode_text（初始化/卫导/纯GNSS/组合导航/纯惯导）、gnss_mode_text（不定位不定向/单点定位/伪距差分/组合推算/RTK固定解/RTK浮点解等）与 has_nav，gga 给出 quality_text，rmc 给出 status_text |
| chassis.get_control、chassis.control | 空参查询与 10 Hz 主题。返回 enabled、raw_enabled、state(idle/action_prepare/action_run/action_stopping/job_unlock/job_park/job_pre_steer/job_raw)、reason、action_id/action/action_done/action_reason、job、lease_ms、feedback_ok/safe/stopped/remote/estop/bumper/charging、target、output、tx{frames,errors,last_gap_ms,max_gap_ms}、counters、last_job |
| chassis.unlock、chassis.park、chassis.stop、chassis.pre_steer | 一次性底盘控制作业，需启动时 `--chassis-tx`（默认只读时 available=false 并带 reason）。unlock/park/pre_steer 返回 accepted=true 后通过 chassis.control 查询结果；stop 请求 500 ms 平滑降速停车，停车确认后停止发送 |
| chassis.velocity、chassis.steering | 持续/定时动作，必须经 START 提交且仅支持单步；velocity 参数 vx_mps/vy_mps/wz_dps（±0.3/±0.3/±30，vy 与 wz 不可同时非零），steering 参数 gear(4t4d/crab)、speed_mps(±0.3)、angle_deg(±90)。START 返回 refresh_ms=100，续期 300 ms；UPDATE 仅允许同档位/同模式且不改变轮向；STOP/RELEASE 进入停车并在停稳（或超时）后发 `motion.finished` 事件（reason=stopped/released/completed/expired 或故障原因） |
| chassis.raw_can | 需同时启用 `--chassis-tx --allow-raw-can`；参数 id（仅 18C4D1D0/18C4D2D0/18C4D7D0）与 data（16 位 hex/8 字节原样），仅在空闲、停稳、反馈新鲜且无安全触发时发送单帧 |
| system.echo | text 为最多 256 个 UTF-16 代码单元的字符串，原样返回 |
| system.list_commands、system.list_topics、system.list_parameters | 空参，数据均在 data.items。主题提供 name、max_hz。命令提供 name、group、title、params、modes、available、reason、requires_control |
| subscribe | topics 为 name、hz 对象数组。完整替换本连接订阅，空数组取消。hz 必须为不超过 max_hz 的整数，非法请求保留旧配置。类型 3 含 topic、t_ms（服务启动以来的发布毫秒）、data |
| device.get_status、device.state | 发现示例。前者空参返回 valid=false、reason=not_connected；后者为 5 Hz 主题，内容相同。当前可见主题为 system.status（5 Hz）、chassis.state（20 Hz）、chassis.control（10 Hz）、demo.state（20 Hz）、device.state（5 Hz）、sv200.state（10 Hz，内容同 sv200.get_status） |
| demo.preview | 发现示例。参数 distance 为 0～10 m 的 double（默认 1），profile 为 smooth/fast 枚举（默认 smooth），成功时原样回显参数 |
| demo.calibrate | 发现示例。available=false、reason="未连接模拟标定设备"，执行返回 UNAVAILABLE |
| demo.set_value、parameter.set | 前者 value 范围 ±100。后者 name 为 demo.scale，value 为 0.1～10，服务重启复位 |
| START | steps 数组 1～64 项，仅 demo.set_value，duration_ms 为 100～600000，单步 0 表示持续。返回 data.action_id、data.refresh_ms |
| UPDATE、KEEPALIVE、STOP、RELEASE | 都传 action_id。UPDATE 另传 args，仅单步可改。每 100 ms 续期，300 ms 未续期清零。两种停止均清零释放，事件类型 4 可能先于应答到达 |

下面各行分别为独立请求，后续动作号替换为实际返回值。

```json
{"cmd":"START","params":{"steps":[{"name":"demo.set_value","args":{"value":3},"duration_ms":0}]}}
{"cmd":"KEEPALIVE","params":{"action_id":"替换我"}}
{"cmd":"UPDATE","params":{"action_id":"替换我","args":{"value":8}}}
{"cmd":"STOP","params":{"action_id":"替换我"}}
```

## 目标设计（以下为原草案）

[架构](ARCHITECTURE.md) · [开发计划](DEVELOPMENT.md) ｜ 2026-12-22

已确定 TCP 长连接、JSON 控制与常规状态、独立的大流量二进制通道。下面的帧值、字段、频率均为联调草案。Python 原型使用逐行 JSON，不能直接接入新帧格式。

## V0.1 联调起点

固定 16 字节帧头，多字节无符号整数采用网络字节序。Python 可用 struct 格式 !HBBBBHII。Length 只计消息体 UTF-8 字节数。

| 偏移 | 字节数 | 字段 | 草案 |
|---|---:|---|---|
| 0 | 2 | Magic | 0x5643 |
| 2 | 1 | Version | 1 |
| 3 | 1 | Type | 1 请求、2 应答、3 状态、4 事件、5 心跳、6 数据流、7 错误 |
| 4 | 1 | Encoding | 1 JSON，2/3 预留 CBOR/Protobuf，4 原始二进制 |
| 5 | 1 | Flags | 0 |
| 6 | 2 | Reserved | 0 |
| 8 | 4 | Sequence | 请求序号，应答回显，推送独立计数 |
| 12 | 4 | Length | 控制通道建议上限 1 MiB |

先验帧头与长度再分配。分段到达继续等待，一次收到多帧逐帧消费。非法头、超长、截断不执行。协议不兼容给出诊断并关闭连接。首个只读请求及模拟应答如下。

```json
{"cmd":"system.get_status","params":{}}
```

```json
{"ok":true,"data":{"mode":"monitor","owner":null,"devices":[],"action_id":null}}
```

## V0.2 发现与订阅

建立会话后查询快照及 system.list_commands、system.list_topics、system.list_parameters。重连刷新描述和订阅，不恢复动作。下面是模拟设备的描述样例。

```json
{"name":"demo.set_value","group":"模拟设备","title":"设置测试值","modes":["once"],"available":true,"reason":null,"requires_control":false,"params":[{"name":"value","type":"double","unit":"m","min":0,"max":2,"default":1}]}
```

数值映射 SpinBox，枚举映射 ComboBox，布尔映射 CheckBox。未知必填类型禁用执行并提示升级。参数注册还应声明只读、运行中可写、仅停稳可写及持久化策略。主题声明字段、单位、最大频率，订阅应答返回实际获准频率。

```json
{"cmd":"subscribe","params":{"topics":[{"name":"chassis.state","hz":10},{"name":"imu.raw","hz":50}]}}
```

状态含 topic、设备来源、采集时间及时间基准、age_ms、valid、data。可取消订阅。常规显示合并为最新快照，原始流按需开启，积压时限流并报告丢帧。动作结果独立保留供重查。

## 动作生命周期

多客户端可观察，运动仅允许一个获得授权的控制会话。运动开放前确定身份认证、控制权申请、过期和撤销机制。下表按操作定义，具体枚举待联调。

| 操作 | 处理规则 |
|---|---|
| START | 携带唯一 request_id、功能名、模式和参数。检查后返回 accepted 和 action_id。同请求重发返回原结果，参数不同则拒绝 |
| UPDATE | 指定会话、动作号及递增修订号。仅应用允许在线更新的字段，拒绝旧版本及过期目标 |
| KEEPALIVE | 只续期指定活动动作。普通网络心跳不续期，超时后的迟到包不能重启运动 |
| STOP | 高优先级撤销目标和后续步骤，进入停车过程，确认实速和轮速后再报停稳 |
| RELEASE | 停稳后释放控制，已被实体遥控接管时直接让权 |
| GET_STATUS | 返回控制源、执行号、步骤、目标、反馈、是否停稳及原因 |

示例按行列出独立消息体，省略帧头。模拟动作不接真实 CAN。

```json
{"cmd":"START","params":{"request_id":"r1","name":"demo.hold","mode":"continuous","value":1}}
{"ok":true,"accepted":true,"action_id":"a1"}
{"cmd":"KEEPALIVE","params":{"action_id":"a1"}}
{"cmd":"UPDATE","params":{"action_id":"a1","revision":1,"value":2}}
{"cmd":"STOP","params":{"action_id":"a1"}}
{"event":"motion.stopped","action_id":"a1","confirmed":true}
{"cmd":"RELEASE","params":{"action_id":"a1"}}
```

区分已受理、执行中、停车中、已停、完成、取消、故障和反馈未知。错误回显请求序号，提供稳定错误码及可读原因，如 BUSY、NO_CONTROL、STALE_FEEDBACK、INVALID_PARAM。建议台架先测 100 ms 动作续期、300 ms 超时，验证积压、抖动、断链与制动距离后再定实车参数。超时依据车端单调时钟，重连不重发历史控制。
