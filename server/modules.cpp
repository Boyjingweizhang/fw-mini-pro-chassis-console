#include "service.h"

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
    return {{"version","0.2.0"},{"mode","monitor"},{"uptime_ms",double(now)},
            {"host",QSysInfo::machineHostName()},{"arch",QSysInfo::currentCpuArchitecture()},
            {"can_tx",false},{"chassis_valid",state.value("valid")},
            {"can",chassis.channel},{"can_error",chassis.error},
            {"sv200",sv200.summary(now)},{"sv200_valid",svState.value("valid")},
            {"sv200_can",sv200.channel},{"sv200_error",sv200.error},
            {"demo_action",demoOwner}};
}

Service::Service() {
    clock.start();
    topics.insert("system.status",Topic{5,[this]{return status();}});
    topics.insert("chassis.state",Topic{20,[this]{return chassis.state(clock.elapsed());}});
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

// Only the in-memory demo output is writable. Never route this path to CAN.
void Session::startStep() {
    const auto step = steps.at(index).toObject();
    service.value = step.value("args").toObject().value("value").toDouble();
    int ms = step.value("duration_ms").toInt();
    deadline = ms ? service.clock.elapsed()+ms : 0;
}
void Session::finish(const QString &reason) {
    if (action.isEmpty()) return;
    qInfo() << "action finished:" << action << reason;
    const auto old = action;
    service.value = 0;
    service.demoOwner.clear();
    action.clear();
    steps = Array{};
    send(4,++serial,{{"event","demo.finished"},{"action_id",old},{"reason",reason}});
}
Json Session::control(QString cmd, const Json &a) {
    auto now = service.clock.elapsed();
    if (cmd=="START") {
        if (!service.demoOwner.isEmpty()) return fail("BUSY");
        const auto list = a.value("steps").toArray();
        if (list.isEmpty() || list.size()>64) return fail("INVALID_STEPS");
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
    if (cmd=="KEEPALIVE") expires = now+300;
    else if (cmd=="UPDATE") {
        auto args = a.value("args").toObject();
        if (steps.size()!=1 || args.size()!=1 || !between(args.value("value"),-100,100))
            return fail("INVALID_PARAM");
        service.value = args.value("value").toDouble();
    } else finish(cmd=="STOP" ? "stopped" : "released");
    return ok({{"step",index+1}});
}
