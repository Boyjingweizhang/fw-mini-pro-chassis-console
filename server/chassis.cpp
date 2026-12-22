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

static bool supportedFeedbackReg(quint8 reg) {
    return reg == 0xd1 || reg == 0xd2 || (reg >= 0xd6 && reg <= 0xda)
        || reg == 0xdc || reg == 0xdd || reg == 0xe1 || reg == 0xe2
        || reg == 0xe3 || reg == 0xe4 || reg == 0xea;
}

static QString feedbackKey(quint8 reg) {
    switch (reg) {
    case 0xd1: return "body";
    case 0xd2: return "steer";
    case 0xd6: return "LF";
    case 0xd7: return "LR";
    case 0xd8: return "RR";
    case 0xd9: return "RF";
    case 0xda: return "io";
    case 0xdc: return "front";
    case 0xdd: return "rear";
    case 0xe1: return "battery";
    case 0xe2: return "battery_flags";
    case 0xe3: return "drive_motor_current";
    case 0xe4: return "steer_motor_current";
    case 0xea: return "fault";
    default: return {};
    }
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
        if ((id & 0x1fff00ffU) != 0x18c400efU || !supportedFeedbackReg(reg))
            continue;
        ingestFrameLocked(id, QByteArray(reinterpret_cast<const char*>(f.data), 8), now);
    }
#else
    Q_UNUSED(now)
#endif
}

void Chassis::ingestFrame(quint32 canId, const QByteArray &data, qint64 now) {
    QMutexLocker locker(&mutex);
    ingestFrameLocked(canId, data, now);
}

void Chassis::ingestFrameLocked(quint32 canId, const QByteArray &data, qint64 now) {
    const auto reg = (canId >> 8) & 255;
    if ((canId & 0x1fff00ffU) != 0x18c400efU || !supportedFeedbackReg(reg))
        return;
    const QString key = feedbackKey(reg);
    quint8 check = 0;
    for (char b : data) check ^= quint8(b);
    if (data.size() != 8 || check) {
        ++invalid;
        samples.remove(key);
        return;
    }
    error.clear();
    quint64 bits = 0;
    for (int i = 0; i < 8; ++i)
        bits |= quint64(quint8(data.at(i))) << (i * 8);
    auto signed16 = [bits](int shift) {
        return qint16(quint16((bits >> shift) & 0xFFFF));
    };
    auto signed12 = [bits](int shift) {
        quint64 value = (bits >> shift) & 0xFFF;
        if (value & 0x800) value |= ~quint64(0xFFF);
        return int(qint64(value));
    };
    Json item{{"counter", int((bits >> 52) & 15)},
              {"hex", QString::fromLatin1(data.toHex())}};
    if (reg == 0xd1 || reg == 0xd2) {
        item["gear"] = int(bits & 15);
        item[reg == 0xd1 ? "vx_mps" : "speed_mps"] = signed16(4) / 1000.;
        item[reg == 0xd1 ? "wz_dps" : "angle_deg"] = signed16(20) / 100.;
        if (reg == 0xd1) item["vy_mps"] = signed16(36) / 1000.;
    } else if (reg >= 0xd6 && reg <= 0xd9) {
        item["speed_mps"] = signed16(0) / 1000.;
        item["pulses"] = int(qFromLittleEndian<qint32>(data.constData() + 2));
    } else if (reg == 0xda) {
        const auto *raw = reinterpret_cast<const quint8*>(data.constData());
        item["bumper"] = raw[3] & 63;
        item["bumper_mask"] = int(raw[3] & 63);
        item["estop"] = bool(raw[5] & 1);
        item["remote"] = bool(raw[5] & 2);
        item["charging"] = (raw[5] >> 2) & 3;
        item["lights_mode"] = bool(raw[0] & 1);
        item["unlock_ack"] = bool(raw[0] & 2);
        item["low_power"] = bool(raw[0] & 4);
        item["low_triggered"] = bool(raw[0] & 8);
        item["headlight"] = bool(raw[1] & 1);
        item["turn_light"] = int((raw[1] >> 2) & 3);
        item["brake_light"] = bool(raw[1] & 16);
        item["low_ratio"] = int(raw[2]);
    } else if (reg == 0xdc || reg == 0xdd) {
        item["left_deg"] = signed16(0) / 100.;
        item["right_deg"] = signed16(16) / 100.;
    } else if (reg == 0xe1) {
        item["voltage_v"] = double(quint16(bits & 0xFFFF)) / 100.0;
        item["current_a"] = double(signed16(16)) / 100.0;
        item["remaining_ah"] = double(quint16((bits >> 32) & 0xFFFF)) / 100.0;
    } else if (reg == 0xe2) {
        item["soc_percent"] = int(bits & 0xFF);
        item["cell_overvoltage_protection"] = bool((bits >> 8) & 1);
        item["cell_undervoltage_protection"] = bool((bits >> 9) & 1);
        item["pack_overvoltage_protection"] = bool((bits >> 10) & 1);
        item["pack_undervoltage_protection"] = bool((bits >> 11) & 1);
        item["charge_overtemp_protection"] = bool((bits >> 12) & 1);
        item["charge_lowtemp_protection"] = bool((bits >> 13) & 1);
        item["discharge_overtemp_protection"] = bool((bits >> 14) & 1);
        item["discharge_lowtemp_protection"] = bool((bits >> 15) & 1);
        item["charge_overcurrent_protection"] = bool((bits >> 16) & 1);
        item["discharge_overcurrent_protection"] = bool((bits >> 17) & 1);
        item["short_circuit_protection"] = bool((bits >> 18) & 1);
        item["front_ic_error"] = bool((bits >> 19) & 1);
        item["software_mos_lock"] = bool((bits >> 20) & 1);
        item["charging"] = bool((bits >> 21) & 1);
        item["heating"] = bool((bits >> 22) & 1);
        item["max_temp_c"] = signed12(28) / 10.0;
        item["min_temp_c"] = signed12(40) / 10.0;
    } else if (reg == 0xe3 || reg == 0xe4) {
        item["left_front_a"] = signed12(0) / 10.0;
        item["left_rear_a"] = signed12(12) / 10.0;
        item["right_front_a"] = signed12(24) / 10.0;
        item["right_rear_a"] = signed12(36) / 10.0;
        item["left_front_stall"] = bool((bits >> 48) & 1);
        item["left_rear_stall"] = bool((bits >> 49) & 1);
        item["right_front_stall"] = bool((bits >> 50) & 1);
        item["right_rear_stall"] = bool((bits >> 51) & 1);
    } else if (reg == 0xea) {
        item["level"] = int(bits & 0xFF);
        item["component"] = int((bits >> 8) & 0xFF);
        item["component_id"] = int((bits >> 16) & 0xFF);
        item["code"] = int((bits >> 24) & 0xFF);
        item["register"] = int((bits >> 32) & 0xFFFF);
    }
    samples[key] = qMakePair(now, item);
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
