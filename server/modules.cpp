#include "service.h"
#include "motion.h"

void Service::add(QString name, QString title, Array fields,
                  std::function<Json(Session &, const Json &)> run) {
    if (commands.contains(name)) qFatal("Duplicate command");
    Json spec{{"name",name},{"title",title},{"params",fields},{"available",true},
              {"reason",QJsonValue()},{"requires_control",false},
              {"group",name.section('.',0,0)},{"modes",Array{"once"}}};
    commands.insert(name,Command{spec,run});
}

Json Service::status() const {
    const qint64 now = clock.elapsed();
    auto state = chassis.state(now);
    const auto svState = sv200.state(now);
    const auto controlState = motion->state(now);
    return {{"version","0.2.0"},{"mode",chassisTxEnabled ? "control" : "monitor"},
            {"uptime_ms",double(now)},
            {"host",QSysInfo::machineHostName()},{"arch",QSysInfo::currentCpuArchitecture()},
            {"can_tx",chassisTxEnabled},{"chassis_valid",state.value("valid")},
            {"can",chassis.channel},{"can_error",chassis.error},
            {"chassis_control",controlState.value("state")},
            {"sv200",sv200.summary(now)},{"sv200_valid",svState.value("valid")},
            {"sv200_can",sv200.channel},{"sv200_error",sv200.error},
            {"demo_action",demoOwner}};
}

Service::Service(bool enableChassisTx, bool enableRawCan)
    : chassisTxEnabled(enableChassisTx), allowRawCan(enableRawCan) {
    clock.start();
    motion = std::make_unique<ChassisControl>(
        [this](qint64 now) { return chassis.state(now); },
        [this](quint32 id, const QByteArray &data) { return chassis.sendFrame(id, data); },
        clock, enableChassisTx, enableRawCan);
    topics.insert("system.status",Topic{5,[this]{return status();}});
    topics.insert("chassis.state",Topic{20,[this]{return chassis.state(clock.elapsed());}});
    topics.insert("chassis.control",Topic{10,[this]{return motion->state(clock.elapsed());}});
    topics.insert("demo.state",Topic{20,[this]{
        return Json{{"value",value},{"scaled",value*scale},{"action_id",demoOwner}};
    }});
    topics.insert("device.state",Topic{5,[]{
        return Json{{"valid",false},{"reason","not_connected"}};
    }});
    topics.insert("sv200.state",Topic{10,[this]{
        return sv200.state(clock.elapsed());
    }});
    Json field{{"name","value"},{"title","模拟值"},{"type","double"},
               {"min",-100},{"max",100},{"default",1}};
    Json param{{"name","demo.scale"},{"title","模拟倍率"},{"type","double"},
               {"min",0.1},{"max",10},{"default",1},{"writable",true}};
    parameters.insert("demo.scale",param);
    add("system.get_status","系统状态",{},[this](Session&,Json){return ok(status());});
    add("system.echo","通信回显",Array{Json{{"name","text"},{"title","文本"},
        {"type","string"},{"default","你好，RK3588"}}},[](Session&,Json a){return ok(a);});
    add("chassis.get_status","底盘快照",{},[this](Session&,Json){
        return ok(chassis.state(clock.elapsed()));
    });
    add("chassis.get_control","底盘控制状态",{},[this](Session&,Json){
        return ok(motion->state(clock.elapsed()));
    });
    auto setControlFlags = [this](const QString &name, bool needsRaw = false) {
        auto &desc = commands[name].description;
        desc["requires_control"] = true;
        if (!chassisTxEnabled) {
            desc["available"] = false;
            desc["reason"] = "未启用底盘发送（启动参数 --chassis-tx）";
        } else if (needsRaw && !allowRawCan) {
            desc["available"] = false;
            desc["reason"] = "原始 CAN 调试未开放（启动参数 --allow-raw-can）";
        }
    };
    add("chassis.unlock","安全停车解锁",{},[this](Session&,Json){
        return motion->unlock(clock.elapsed());
    });
    setControlFlags("chassis.unlock");
    add("chassis.park","驻车",{},[this](Session&,Json){
        return motion->park(clock.elapsed());
    });
    setControlFlags("chassis.park");
    add("chassis.stop","平稳停车",{},[this](Session&,Json){
        return motion->stop(clock.elapsed());
    });
    setControlFlags("chassis.stop");

    const Json vxField{{"name","vx_mps"},{"title","车体 X 速度"},{"type","double"},
                       {"unit","m/s"},{"min",-0.3},{"max",0.3},{"default",0}};
    const Json vyField{{"name","vy_mps"},{"title","车体 Y 速度"},{"type","double"},
                       {"unit","m/s"},{"min",-0.3},{"max",0.3},{"default",0}};
    const Json wzField{{"name","wz_dps"},{"title","偏航角速度"},{"type","double"},
                       {"unit","°/s"},{"min",-30},{"max",30},{"default",0}};
    add("chassis.velocity","D1D0 车体速度控制",Array{vxField,vyField,wzField},
        [](Session&,Json){ return fail("USE_CONTROL_START"); });
    {
        auto &desc = commands["chassis.velocity"].description;
        desc["modes"] = Array{"continuous","timed"};
        desc["refresh_ms"] = 100;
        desc["timeout_ms"] = 300;
        desc["allow_update"] = true;
    }
    setControlFlags("chassis.velocity");

    const Json gearField{{"name","gear"},{"title","档位模式"},{"type","enum"},
                         {"options",Array{"4t4d","crab"}},{"default","crab"}};
    const Json speedField{{"name","speed_mps"},{"title","虚拟轮速度"},{"type","double"},
                          {"unit","m/s"},{"min",-0.3},{"max",0.3},{"default",0}};
    const Json angleField{{"name","angle_deg"},{"title","虚拟轮角度"},{"type","double"},
                          {"unit","°"},{"min",-90},{"max",90},{"default",0}};
    add("chassis.steering","D2D0 虚拟轮控制",Array{gearField,speedField,angleField},
        [](Session&,Json){ return fail("USE_CONTROL_START"); });
    {
        auto &desc = commands["chassis.steering"].description;
        desc["modes"] = Array{"continuous","timed"};
        desc["refresh_ms"] = 100;
        desc["timeout_ms"] = 300;
        desc["allow_update"] = true;
    }
    setControlFlags("chassis.steering");
    add("chassis.pre_steer","预转向",Array{gearField,angleField},[this](Session&,Json a){
        return motion->preSteer(a.value("gear").toString(), a.value("angle_deg").toDouble(),
                                clock.elapsed());
    });
    setControlFlags("chassis.pre_steer");
    add("chassis.raw_can","受限原始 CAN 调试",Array{
            Json{{"name","id"},{"title","CAN ID (hex)"},{"type","string"},
                 {"default","18C4D1D0"}},
            Json{{"name","data"},{"title","8 字节数据 (hex)"},{"type","string"},
                 {"default","0000000000000000"}}}, [this](Session&,Json a){
        bool okId = false;
        const QString idText = a.value("id").toString().trimmed().remove("0x", Qt::CaseInsensitive);
        const quint32 id = idText.toUInt(&okId, 16);
        QString hex = a.value("data").toString().remove(' ');
        if (!okId || hex.size() != 16) return fail("INVALID_PARAM");
        const QByteArray data = QByteArray::fromHex(hex.toLatin1());
        if (data.size() != 8) return fail("INVALID_PARAM");
        return motion->rawCan(id, data, clock.elapsed());
    });
    setControlFlags("chassis.raw_can", true);

    add("sv200.get_status","SV200 快照",{},[this](Session&,Json){
        return ok(sv200.state(clock.elapsed()));
    });
    add("demo.set_value","模拟量写入",Array{field},[this](Session&,Json a){
        if (!demoOwner.isEmpty()) return fail("BUSY");
        value = a.value("value").toDouble();
        return ok(a);
    });
    auto &desc = commands["demo.set_value"].description;
    desc["modes"] = Array{"once","continuous","timed"};
    desc["refresh_ms"] = 100;
    desc["timeout_ms"] = 300;
    desc["allow_update"] = true;

    // Discovery example: unit, range, default, enum options and a disabled command with reason.
    const Json distanceField{{"name","distance"},{"title","模拟距离"},{"type","double"},
                             {"unit","m"},{"min",0},{"max",10},{"default",1}};
    const Json profileField{{"name","profile"},{"title","模拟模式"},{"type","enum"},
                            {"options",Array{"smooth","fast"}},{"default","smooth"}};
    add("demo.preview","模拟参数预览",Array{distanceField,profileField},
        [](Session&,Json a){return ok(a);});
    add("device.get_status","设备状态",{},[](Session&,Json){
        return ok({{"valid",false},{"reason","not_connected"}});
    });
    add("demo.calibrate","模拟标定",{},[](Session&,Json){
        return ok({{"calibrated",true}});
    });
    commands["demo.calibrate"].description["available"] = false;
    commands["demo.calibrate"].description["reason"] = "未连接模拟标定设备";

    add("system.list_parameters","参数表",{},[this](Session&,Json){
        Array items;
        for (auto spec: parameters) {
            spec["value"] = scale;
            items.append(spec);
        }
        return ok({{"items",items}});
    });
    param["name"]="value";
    add("parameter.set","设置参数",Array{Json{{"name","name"},{"type","enum"},
        {"options",Array{"demo.scale"}},{"default","demo.scale"}},param},
        [this](Session&,Json a){scale=a.value("value").toDouble();return ok(a);});
    add("system.list_topics","主题表",{},[this](Session&,Json){
        Array items;
        for (auto it=topics.cbegin();it!=topics.cend();++it)
            items.append(Json{{"name",it.key()},{"max_hz",it->maxHz}});
        return ok({{"items",items}});
    });
    add("system.list_commands","指令表",{},[this](Session&,Json){
        Array items;
        for (const auto &cmd: commands) items.append(cmd.description);
        return ok({{"items",items}});
    });
}

Service::~Service() = default;

// Only the in-memory demo output is writable. Chassis actions go through ChassisControl.
void Session::startStep() {
    const auto step = steps.at(index).toObject();
    service.value = step.value("args").toObject().value("value").toDouble();
    int ms = step.value("duration_ms").toInt();
    deadline = ms ? service.clock.elapsed()+ms : 0;
}
void Session::finish(const QString &reason) {
    if (action.isEmpty()) return;
    const auto old = action;
    qInfo() << "action finished:" << old << reason;
    if (chassisAction) {
        const bool done = !service.motion->doneReason(old).isEmpty();
        if (done) service.motion->clearAction(old);
        else service.motion->abortAction(old, reason, service.clock.elapsed());
        action.clear();
        steps = Array{};
        chassisAction = false;
        stopPending = false;
        stopReason.clear();
        send(4,++serial,{{"event","motion.finished"},{"action_id",old},{"reason",reason}});
        return;
    }
    service.value = 0;
    service.demoOwner.clear();
    action.clear();
    steps = Array{};
    send(4,++serial,{{"event","demo.finished"},{"action_id",old},{"reason",reason}});
}
Json Session::control(QString cmd, const Json &a) {
    auto now = service.clock.elapsed();
    if (cmd=="START") {
        const auto list = a.value("steps").toArray();
        if (list.isEmpty() || list.size()>64) return fail("INVALID_STEPS");
        const auto first = list.at(0).toObject();
        const QString firstName = first.value("name").toString();
        if (firstName=="chassis.velocity" || firstName=="chassis.steering") {
            if (!action.isEmpty() || !service.demoOwner.isEmpty()) return fail("BUSY");
            if (list.size()!=1) return fail("INVALID_STEP");
            const auto args = first.value("args").toObject();
            const int ms = first.value("duration_ms").toInt(-1);
            if (!((ms==0 && list.size()==1) || (ms>=100 && ms<=600000)))
                return fail("INVALID_STEP");
            const QString newId = QUuid::createUuid().toString();
            const Json started = service.motion->startAction(newId, firstName, args, ms, now);
            if (!started.value("ok").toBool()) return started;
            action = newId;
            steps = list;
            index = 0;
            chassisAction = true;
            stopPending = false;
            stopReason.clear();
            expires = now + 300;
            deadline = ms ? now + ms : 0;
            return ok({{"action_id",action},{"refresh_ms",100}});
        }
        if (!service.demoOwner.isEmpty()) return fail("BUSY");
        for (auto item: list) {
            const auto step = item.toObject();
            const auto args = step.value("args").toObject();
            int ms = step.value("duration_ms").toInt(-1);
            if (step.value("name").toString()!="demo.set_value" || args.size()!=1 ||
                !between(args.value("value"),-100,100) ||
                !((ms==0 && list.size()==1) || (ms>=100 && ms<=600000)))
                return fail("INVALID_STEP");
        }
        steps = list;
        index = 0;
        action = QUuid::createUuid().toString();
        service.demoOwner = action;
        expires = now+300;
        startStep();
        return ok({{"action_id",action},{"refresh_ms",100}});
    }
    if (action.isEmpty() || a.value("action_id").toString()!=action)
        return fail("NO_CONTROL");
    if (chassisAction) {
        if (cmd=="KEEPALIVE") {
            if (stopPending || !service.motion->keepaliveAction(action, now))
                return fail("NO_CONTROL");
            expires = now + 300;
            return ok({{"step",1}});
        }
        if (cmd=="UPDATE") {
            if (stopPending) return fail("NO_CONTROL");
            const Json result = service.motion->updateAction(
                action, a.value("args").toObject(), now);
            if (!result.value("ok").toBool()) return result;
            return ok({{"step",1}});
        }
        if (cmd=="STOP" || cmd=="RELEASE") {
            const QString reason = cmd=="STOP" ? "stopped" : "released";
            if (!stopPending) {
                const Json result = service.motion->requestStopAction(action, reason, now);
                if (!result.value("ok").toBool()) {
                    if (!service.motion->doneReason(action).isEmpty()) return ok({{"step",1}});
                    return result;
                }
                stopPending = true;
                stopReason = reason;
            }
            return ok({{"step",1}});
        }
        return fail("UNKNOWN_COMMAND");
    }
    if (cmd=="KEEPALIVE") expires = now+300;
    else if (cmd=="UPDATE") {
        auto args = a.value("args").toObject();
        if (steps.size()!=1 || args.size()!=1 || !between(args.value("value"),-100,100))
            return fail("INVALID_PARAM");
        service.value = args.value("value").toDouble();
    } else finish(cmd=="STOP" ? "stopped" : "released");
    return ok({{"step",index+1}});
}
