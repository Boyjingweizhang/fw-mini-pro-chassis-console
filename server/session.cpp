#include "service.h"
#include "motion.h"

constexpr int MaxBody = 1024*1024;
Session::Session(Service &s, QTcpSocket *p) : QObject(p->parent()), service(s), socket(p) {
    p->setParent(this);
    p->setReadBufferSize(MaxBody+16);
    lastRead = s.clock.elapsed();
    connect(p,&QTcpSocket::readyRead,this,&Session::read);
    qInfo() << "client connected" << p->peerAddress().toString() << p->peerPort();
    connect(p,&QTcpSocket::disconnected,this,[this]{
        qInfo() << "client disconnected";
        timer.stop();
        finish("disconnected");
        deleteLater();
    });
    connect(&timer,&QTimer::timeout,this,&Session::tick);
    timer.start(10);
    if (p->bytesAvailable()) read();
}

void Session::send(int type, quint32 seq, const Json &msg) {
    if (socket->state() != QAbstractSocket::ConnectedState) return;
    auto data = QJsonDocument(msg).toJson(QJsonDocument::Compact);
    if (socket->bytesToWrite() > MaxBody || data.size()>MaxBody) {
        socket->abort();
        return;
    }
    QByteArray frame;
    QDataStream h(&frame,QIODevice::WriteOnly);
    h << quint16(0x5643) << quint8(1) << quint8(type) << quint8(1)
      << quint8(0) << quint16(0) << seq << quint32(data.size());
    socket->write(frame+data);
}

void Session::read() {
    input += socket->readAll();
    int offset = 0;
    while (input.size()-offset >= 16) {
        auto h = input.constData()+offset;
        const auto seq = qFromBigEndian<quint32>(h+8);
        const auto len = qFromBigEndian<quint32>(h+12);
        if (qFromBigEndian<quint32>(h)!=0x56430101 ||
            qFromBigEndian<quint32>(h+4)!=0x01000000 || len>MaxBody || !len) {
            qWarning() << "bad frame header, seq" << seq << "length" << len;
            send(7,seq,fail("BAD_HEADER"));
            socket->disconnectFromHost();
            return;
        }
        if (input.size()-offset-16 < int(len)) break;
        auto doc = QJsonDocument::fromJson(input.mid(offset+16,int(len)));
        offset += 16+int(len);
        lastRead = service.clock.elapsed();
        if (!action.isEmpty() && !stopPending && lastRead>=expires) {
            if (chassisAction) {
                if (service.motion->requestStopAction(action,"expired",lastRead)
                        .value("ok").toBool()) {
                    stopPending = true;
                    stopReason = "expired";
                } else {
                    finish("expired");
                }
            } else {
                finish("expired");
            }
        }
        auto reply = doc.isObject() ? execute(doc.object()) : fail("INVALID_JSON");
        send(reply.value("ok").toBool()?2:7, seq, reply);
        if (socket->state()!=QAbstractSocket::ConnectedState) return;
    }
    input.remove(0,offset);
}

void Session::tick() {
    auto now = service.clock.elapsed();
    if (now-lastRead>30000) { socket->abort(); return; }
    if (chassisAction) {
        const QString done = service.motion->doneReason(action);
        if (!done.isEmpty()) {
            stopPending = false;
            finish(done);
        } else if (!stopPending) {
            if (now>=expires) {
                if (service.motion->requestStopAction(action,"expired",now)
                        .value("ok").toBool()) {
                    stopPending = true;
                    stopReason = "expired";
                } else {
                    finish("expired");
                }
            } else if (deadline && now>=deadline) {
                if (service.motion->requestStopAction(action,"completed",now)
                        .value("ok").toBool()) {
                    stopPending = true;
                    stopReason = "completed";
                } else {
                    finish("completed");
                }
            }
        }
    } else if (!action.isEmpty()) {
        if (now>=expires) finish("expired");
        else if (deadline && now>=deadline) {
            if (++index < steps.size()) startStep();
            else finish("completed");
        }
    }
    if (socket->bytesToWrite()>65536) return;
    for (auto it=subscriptions.begin();it!=subscriptions.end();++it) {
        if (now < it->next) continue;
        it->next = now+it->ms;
        send(3,++serial,{{"topic",it.key()},{"t_ms",double(now)},
                         {"data",service.topics.value(it.key()).snapshot()}});
    }
}

Json Session::execute(const Json &request) {
    auto name = request.value("cmd").toString();
    if (!request.value("params").isObject()) return fail("INVALID_PARAM");
    auto args = request.value("params").toObject();
    if (name=="subscribe") {
        auto list = args.value("topics");
        if (!list.isArray()) return fail("INVALID_PARAM");
        QMap<QString,Subscription> next;
        for (auto item : list.toArray()) {
            auto o = item.toObject();
            auto topic = o.value("name").toString();
            const auto hzValue = o.value("hz");
            const int hz = hzValue.toInt();
            if (!hzValue.isDouble() || hzValue.toDouble() != double(hz)
                || hz<1 || hz>service.topics.value(topic).maxHz || next.contains(topic))
                return fail("INVALID_TOPIC_OR_RATE");
            next.insert(topic,Subscription{(1000+hz-1)/hz,0});
        }
        subscriptions = next;
        return ok({{"topics",list}});
    }
    if (QStringList{"START","UPDATE","KEEPALIVE","STOP","RELEASE"}.contains(name))
        return control(name,args);
    auto it = service.commands.constFind(name);
    if (it==service.commands.cend()) return fail("UNKNOWN_COMMAND");
    if (!it->description.value("available").toBool()) return fail("UNAVAILABLE");
    auto fields = it->description.value("params").toArray();
    if (fields.size()!=args.size()) return fail("INVALID_PARAM");
    for (auto f : fields) {
        auto spec = f.toObject();
        auto v = args.value(spec.value("name").toString());
        auto type = spec.value("type").toString();
        bool valid = false;
        if (type=="double" || type=="int")
            valid = between(v,spec.value("min").toDouble(),spec.value("max").toDouble())
                    && (type=="double" || v.toInt()==v.toDouble());
        if (type=="string") valid = v.isString() && v.toString().size()<=256;
        if (type=="bool") valid = v.isBool();
        if (type=="enum") valid = spec.value("options").toArray().contains(v);
        if (!valid) return fail("INVALID_PARAM");
    }
    return it->run(*this,args);
}
