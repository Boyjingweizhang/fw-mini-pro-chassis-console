#include "service.h"
#ifdef Q_OS_LINUX
#include <linux/can.h>
#include <net/if.h>
#include <sys/socket.h>
#include <unistd.h>
#include <cerrno>
#include <cstring>
#endif

Chassis::~Chassis() {
#ifdef Q_OS_LINUX
    if (fd >= 0) ::close(fd);
#endif
}
void Chassis::openBus(const QString &name) {
    channel = name;
#ifdef Q_OS_LINUX
    sockaddr_can addr{};
    addr.can_family = AF_CAN;
    addr.can_ifindex = int(if_nametoindex(name.toLocal8Bit().constData()));
    if (!addr.can_ifindex) { error = "interface not found"; return; }
    fd = ::socket(PF_CAN, SOCK_RAW | SOCK_NONBLOCK | SOCK_CLOEXEC, CAN_RAW);
    if (fd < 0) { error = QString::fromLocal8Bit(strerror(errno)); return; }
    if (::bind(fd, reinterpret_cast<sockaddr*>(&addr), sizeof(addr)) < 0) {
        error = QString::fromLocal8Bit(strerror(errno));
        ::close(fd);
        fd = -1;
    }
#else
    error = "SocketCAN requires Linux";
#endif
}

bool Chassis::sendFrame(quint32 canId, const QByteArray &data) {
#ifdef Q_OS_LINUX
    QMutexLocker locker(&txMutex);
    if (fd < 0 || data.size() != 8) {
        QMutexLocker stats(&mutex);
        ++txErrors;
        return false;
    }
    can_frame frame{};
    frame.can_id = canId | CAN_EFF_FLAG;
    frame.can_dlc = 8;
    std::memcpy(frame.data, data.constData(), 8);
    const auto count = ::write(fd, &frame, sizeof(frame));
    if (count != int(sizeof(frame))) {
        QMutexLocker stats(&mutex);
        ++txErrors;
        return false;
    }
    {
        QMutexLocker stats(&mutex);
        ++transmitted;
    }
    return true;
#else
    Q_UNUSED(canId)
    Q_UNUSED(data)
    ++txErrors;
    return false;
#endif
}

void Chassis::poll(qint64 now) {
#ifdef Q_OS_LINUX
    if (fd < 0) return;
    QMutexLocker locker(&mutex);
    for (int n = 0; n < 128; ++n) {
        can_frame f{};
        const auto count = ::read(fd, &f, sizeof(f));
        if (count < 0) {
            if (errno != EAGAIN && errno != EWOULDBLOCK)
                error = QString::fromLocal8Bit(strerror(errno));
            break;
        }
        if (count != sizeof(f)) break;
        ++received;
        if (!(f.can_id & CAN_EFF_FLAG) || (f.can_id & (CAN_RTR_FLAG | CAN_ERR_FLAG))) continue;
        const auto id = f.can_id & CAN_EFF_MASK;
        const auto reg = (id >> 8) & 255;
        if ((id & 0x1fff00ffU) != 0x18c400efU ||
            !(reg == 0xd1 || reg == 0xd2 || (reg >= 0xd6 && reg <= 0xda)
              || reg == 0xdc || reg == 0xdd)) continue;
        quint8 check = 0;
        for (auto b : f.data) check ^= b;
        if (f.can_dlc != 8 || check) {
            ++invalid;
            if (reg==0xd1) samples.remove("body");
            if (reg==0xda) samples.remove("io");
            continue;
        }
        error.clear();
        const quint64 bits = qFromLittleEndian<quint64>(f.data);
        auto signed16 = [bits](int shift) { return qint16((bits >> shift) & 65535); };
        Json data{{"counter",int((bits>>52)&15)},
                  {"hex",QString::fromLatin1(QByteArray(reinterpret_cast<const char*>(f.data),8).toHex())}};
        QString key;
        if (reg == 0xd1 || reg == 0xd2) {
            key = reg == 0xd1 ? "body" : "steer";
            data["gear"] = int(bits&15);
            data[reg == 0xd1 ? "vx_mps" : "speed_mps"] = signed16(4)/1000.;
            data[reg == 0xd1 ? "wz_dps" : "angle_deg"] = signed16(20)/100.;
            if (reg == 0xd1) data["vy_mps"] = signed16(36)/1000.;
        } else if (reg <= 0xd9) {
            key = QStringList{"LF","LR","RR","RF"}.at(int(reg-0xd6));
            data["speed_mps"] = signed16(0)/1000.;
            data["pulses"] = int(qFromLittleEndian<qint32>(f.data+2));
        } else if (reg == 0xda) {
            key = "io";
            data["bumper"] = f.data[3]&63;
            data["bumper_mask"] = int(f.data[3]&63);
            data["estop"] = bool(f.data[5]&1);
            data["remote"] = bool(f.data[5]&2);
            data["charging"] = (f.data[5]>>2)&3;
            data["lights_mode"] = bool(f.data[0]&1);
            data["unlock_ack"] = bool(f.data[0]&2);
            data["low_power"] = bool(f.data[0]&4);
            data["low_triggered"] = bool(f.data[0]&8);
            data["headlight"] = bool(f.data[1]&1);
            data["turn_light"] = int((f.data[1]>>2)&3);
            data["brake_light"] = bool(f.data[1]&16);
            data["low_ratio"] = int(f.data[2]);
        } else {
            key = reg == 0xdc ? "front" : "rear";
            data["left_deg"] = signed16(0)/100.;
            data["right_deg"] = signed16(16)/100.;
        }
        samples[key] = qMakePair(now,data);
    }
#else
    Q_UNUSED(now)
#endif
}

Json Chassis::state(qint64 now) const {
    QMutexLocker locker(&mutex);
    Json out{{"channel",channel},{"bound",fd>=0},{"error",error},
             {"rx",double(received)},{"invalid",double(invalid)},
             {"tx",double(transmitted)},{"tx_errors",double(txErrors)}};
    for (auto it = samples.cbegin(); it != samples.cend(); ++it) {
        auto data = it->second;
        const auto age = now-it->first;
        data["age_ms"] = double(age);
        data["valid"] = age < 150 && error.isEmpty();
        out[it.key()] = data;
    }
    out["valid"] = out.value("body").toObject().value("valid").toBool()
                && out.value("io").toObject().value("valid").toBool();
    return out;
}
