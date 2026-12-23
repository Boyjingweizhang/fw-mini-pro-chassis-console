#include "service.h"
#include <cmath>
#include <cstring>
#ifdef Q_OS_LINUX
#include <linux/can.h>
#include <linux/can/raw.h>
#include <net/if.h>
#include <sys/socket.h>
#include <unistd.h>
#include <cerrno>
#endif

namespace {

constexpr int CanId = 0x123;
constexpr qint64 GapMs = 500;
constexpr qint64 ValidWindowMs = 2000;

quint32 crc32Calc(const QByteArray &data, quint32 init, bool finalXor) {
    quint32 crc = init;
    for (unsigned char byte : data) {
        crc ^= byte;
        for (int bit = 0; bit < 8; ++bit)
            crc = (crc >> 1) ^ (0xEDB88320U & (0U - (crc & 1U)));
    }
    return finalXor ? (crc ^ 0xFFFFFFFFU) : crc;
}

QString crcMode(const QByteArray &packet) {
    if (packet.size() < 4) return {};
    const quint32 expected = qFromLittleEndian<quint32>(
        reinterpret_cast<const uchar *>(packet.constData() + packet.size() - 4));
    const QByteArray data = packet.left(packet.size() - 4);
    const QByteArray payload = packet.mid(22, packet.size() - 26);
    for (const auto &pair : QList<QPair<QString, QByteArray>>{
             {QStringLiteral("frame"), data}, {QStringLiteral("payload"), payload}}) {
        if (crc32Calc(pair.second, 0xFFFFFFFFU, true) == expected)
            return pair.first + "/crc32";
        if (crc32Calc(pair.second, 0U, false) == expected)
            return pair.first + "/init0-xor0";
    }
    return {};
}

bool finiteNumber(const QString &text, bool &ok) {
    if (text.isEmpty()) { ok = true; return false; }
    const double value = text.toDouble(&ok);
    if (ok && !std::isfinite(value)) { ok = false; return false; }
    return ok;
}

QJsonValue jsonNumber(const QString &text, bool &valid) {
    bool ok = true;
    const bool present = finiteNumber(text, ok);
    if (!ok) { valid = false; return QJsonValue(); }
    return present ? QJsonValue(text.toDouble()) : QJsonValue();
}

QJsonValue jsonInt(const QString &text, bool &valid) {
    if (text.isEmpty()) return QJsonValue();
    bool ok = false;
    const int value = text.toInt(&ok);
    if (!ok) { valid = false; return QJsonValue(); }
    return QJsonValue(value);
}

QJsonValue jsonString(const QString &text) {
    return text.isEmpty() ? QJsonValue() : QJsonValue(text);
}

QString insModeText(int mode) {
    switch (mode) {
    case 0: return QStringLiteral("初始化");
    case 1: return QStringLiteral("卫导/纯GNSS");
    case 2: return QStringLiteral("组合导航");
    case 3: return QStringLiteral("纯惯导");
    default: return QStringLiteral("未知(%1)").arg(mode);
    }
}

QString gnssModeText(int mode) {
    switch (mode) {
    case 0: return QStringLiteral("不定位不定向");
    case 1: return QStringLiteral("单点定位定向");
    case 2: return QStringLiteral("伪距差分");
    case 3: return QStringLiteral("组合推算");
    case 4: return QStringLiteral("RTK固定解");
    case 5: return QStringLiteral("RTK浮点解");
    case 6: return QStringLiteral("单点定位不定向");
    case 7: return QStringLiteral("伪距差分不定向");
    case 8: return QStringLiteral("RTK固定解不定向");
    case 9: return QStringLiteral("RTK浮点解不定向");
    default: return QStringLiteral("未知(%1)").arg(mode);
    }
}

QString ggaQualityText(int quality) {
    switch (quality) {
    case 0: return QStringLiteral("无定位");
    case 1: return QStringLiteral("单点定位");
    case 2: return QStringLiteral("差分定位");
    case 3: return QStringLiteral("PPS定位");
    case 4: return QStringLiteral("RTK固定解");
    case 5: return QStringLiteral("RTK浮点解");
    case 6: return QStringLiteral("推算");
    case 7: return QStringLiteral("手动定位");
    case 8: return QStringLiteral("模拟定位");
    default: return QStringLiteral("未知(%1)").arg(quality);
    }
}

void addNavigationMode(Json &d, int status) {
    const int insMode = status & 15;
    const int gnssMode = (status >> 4) & 15;
    d["ins_mode"] = insMode;
    d["gnss_mode"] = gnssMode;
    d["ins_mode_text"] = insModeText(insMode);
    d["gnss_mode_text"] = gnssModeText(gnssMode);
    d["has_nav"] = status != 0 && insMode >= 1 && insMode <= 3;
}

bool coordinate(const QString &text, const QString &hemi, QChar pos, QChar neg,
                QJsonValue &out, bool &valid) {
    if (text.isEmpty() || (hemi != QString(pos) && hemi != QString(neg))) {
        out = QJsonValue();
        return true;
    }
    bool ok = false;
    const double raw = text.toDouble(&ok);
    if (!ok || !std::isfinite(raw)) { valid = false; return false; }
    const double deg = std::floor(raw / 100.0);
    const double minutes = raw - deg * 100.0;
    const double result = deg + minutes / 60.0;
    const double limit = (pos == 'N') ? 90.0 : 180.0;
    if (minutes >= 60.0 || result < 0.0 || result > limit) { valid = false; return false; }
    out = QJsonValue(hemi == QString(pos) ? result : -result);
    return true;
}

QJsonArray parsePrns(const QStringList &fields) {
    QJsonArray out;
    for (int i = 3; i < 15 && i < fields.size(); ++i)
        if (!fields.at(i).isEmpty()) out.append(fields.at(i));
    return out;
}

QJsonObject parseGsv(const QString &header, const QStringList &a, int count, bool &valid) {
    auto field = [&](int i) { return i >= 0 && i < a.size() ? a.at(i) : QString(); };
    const QJsonValue totalValue = jsonInt(field(0), valid);
    const QJsonValue partValue = jsonInt(field(1), valid);
    const int total = totalValue.isDouble() ? totalValue.toInt() : 0;
    const int part = partValue.isDouble() ? partValue.toInt() : 0;
    if (!valid || total < 1 || part < 1 || part > total || total > 99) {
        valid = false;
        return {};
    }
    const QJsonValue signal = ((count - 3) % 4 == 1) ? jsonString(a.value(count - 1)) : QJsonValue();
    QJsonArray satellites;
    const int end = qMin(count - 3, 19);
    for (int i = 3; i < end; i += 4) {
        if (i >= a.size() || a.at(i).isEmpty()) continue;
        Json satellite{{"prn", a.at(i)},
                       {"elevation_deg", jsonNumber(a.value(i + 1), valid)},
                       {"azimuth_deg", jsonNumber(a.value(i + 2), valid)},
                       {"snr", jsonNumber(a.value(i + 3), valid)}};
        satellites.append(satellite);
    }
    Json d{{"type", "GSV"}, {"header", header},
           {"parts", total}, {"part", part},
           {"visible", jsonInt(field(2), valid)},
           {"signal", signal}, {"satellites", satellites}};
    return d;
}

QJsonObject parseAscii(const QByteArray &body, bool &valid) {
    valid = true;
    const QString text = QString::fromLatin1(body);
    const QStringList fields = text.split(',', Qt::KeepEmptyParts);
    if (fields.isEmpty()) { valid = false; return {}; }
    const QString header = fields.at(0);
    const QString kind = header.endsWith("INSPVAXA") ? QStringLiteral("INSPVAXA")
                                                     : header.right(3);
    static const QStringList types{"GGA", "GSA", "GSV", "RMC", "INSPVATZCB", "INSPVAXA"};
    if (!types.contains(kind)) return {};
    const QStringList a = fields.mid(1);
    const int count = a.size();
    auto field = [&](int i) { return i >= 0 && i < count ? a.at(i) : QString(); };

    Json d{{"type", kind}, {"header", header}};
    if (kind == "GGA") {
        QJsonValue lat, lon;
        coordinate(field(1), field(2), 'N', 'S', lat, valid);
        coordinate(field(3), field(4), 'E', 'W', lon, valid);
        d["utc"] = jsonString(field(0));
        d["lat"] = lat;
        d["lon"] = lon;
        const QJsonValue quality = jsonInt(field(5), valid);
        d["quality"] = quality;
        d["quality_text"] = quality.isDouble() ? QJsonValue(ggaQualityText(quality.toInt()))
                                               : QJsonValue();
        d["satellites"] = jsonInt(field(6), valid);
        d["hdop"] = jsonNumber(field(7), valid);
        d["altitude_m"] = jsonNumber(field(8), valid);
        d["geoid_m"] = jsonNumber(field(10), valid);
        d["age_s"] = jsonNumber(field(12), valid);
        d["station"] = jsonString(field(13));
    } else if (kind == "RMC") {
        QJsonValue lat, lon;
        coordinate(field(2), field(3), 'N', 'S', lat, valid);
        coordinate(field(4), field(5), 'E', 'W', lon, valid);
        d["utc"] = jsonString(field(0));
        const QString status = field(1);
        d["status"] = jsonString(status);
        if (status == "A") d["status_text"] = QStringLiteral("有效");
        else if (status == "V") d["status_text"] = QStringLiteral("无效");
        else d["status_text"] = QJsonValue();
        d["lat"] = lat;
        d["lon"] = lon;
        d["speed_knots"] = jsonNumber(field(6), valid);
        d["course_deg"] = jsonNumber(field(7), valid);
        d["date_ddmmyy"] = jsonString(field(8));
        d["variation_deg"] = jsonNumber(field(9), valid);
        d["variation_dir"] = jsonString(field(10));
        d["mode"] = jsonString(field(11));
        d["nav_status"] = jsonString(field(12));
    } else if (kind == "GSA") {
        d["mode"] = jsonString(field(0));
        d["fix"] = jsonInt(field(1), valid);
        d["prns"] = parsePrns(fields);
        d["pdop"] = jsonNumber(field(14), valid);
        d["hdop"] = jsonNumber(field(15), valid);
        d["vdop"] = jsonNumber(field(16), valid);
        d["system"] = jsonString(field(17));
    } else if (kind == "GSV") {
        d = parseGsv(header, a, count, valid);
    } else {
        static const QStringList names{
            "status", "week", "seconds", "lat", "lon", "alt_m", "vn", "ve", "vu",
            "roll", "pitch", "yaw", "ns", "ns2", "age_s", "std_lat", "std_lon",
            "std_alt", "std_vn", "std_ve", "std_vu", "std_roll", "std_pitch", "std_yaw"};
        for (int i = 0; i < names.size(); ++i) {
            if (i == 0 || i == 1 || i == 12 || i == 13)
                d[names.at(i)] = jsonInt(field(i), valid);
            else
                d[names.at(i)] = jsonNumber(field(i), valid);
        }
        const QJsonValue status = d.value("status");
        if (status.isDouble()) {
            addNavigationMode(d, status.toInt());
        } else {
            d["ins_mode"] = QJsonValue();
            d["gnss_mode"] = QJsonValue();
            d["ins_mode_text"] = QJsonValue();
            d["gnss_mode_text"] = QJsonValue();
            d["has_nav"] = false;
        }
    }
    return d;
}

QJsonObject parseBinary(const QByteArray &packet, const QString &checksum) {
    const int base = 22;
    auto u16 = [&](int off) {
        return int(qFromLittleEndian<quint16>(
            reinterpret_cast<const uchar *>(packet.constData() + base + off)));
    };
    auto f32 = [&](int off) {
        const quint32 bits = qFromLittleEndian<quint32>(
            reinterpret_cast<const uchar *>(packet.constData() + base + off));
        float value;
        std::memcpy(&value, &bits, sizeof(value));
        return std::isfinite(value) ? QJsonValue(double(value)) : QJsonValue();
    };
    const int size = qFromLittleEndian<quint16>(
        reinterpret_cast<const uchar *>(packet.constData() + 4));
    const int msgId = qFromLittleEndian<quint16>(
        reinterpret_cast<const uchar *>(packet.constData() + 6));
    const int headerWeek = qFromLittleEndian<quint16>(
        reinterpret_cast<const uchar *>(packet.constData() + 8));
    const quint32 towMs = qFromLittleEndian<quint32>(
        reinterpret_cast<const uchar *>(packet.constData() + 10));
    Json d{{"type", "INSPVATZCB"}, {"msg_id", msgId}, {"payload_bytes", size},
           {"header_week", headerWeek}, {"header_ms", double(towMs)},
           {"time_type", int(uchar(packet.at(18)))}, {"checksum", checksum}};
    d["week"] = u16(0);
    d["seconds"] = f32(2);
    d["lat"] = f32(10);
    d["lon"] = f32(18);
    static const char *const names2[] = {
        "alt_m", "undulation_m", "ve", "vn", "vu", "pitch", "roll", "yaw",
        "std_lat", "std_lon", "std_alt", "std_ve", "std_vn", "std_vu",
        "std_pitch", "std_roll", "std_yaw", "vgyro_x", "vgyro_y", "vgyro_z",
        "vacccar_x", "vacccar_y", "vacccar_z", "speed", "heading", "heading2"};
    for (int i = 0; i < 26; ++i) d[names2[i]] = f32(26 + i * 4);
    const int statusValue = u16(130);
    d["status"] = statusValue;
    addNavigationMode(d, statusValue);
    d["age_s"] = f32(132);
    d["ns"] = u16(136);
    d["ns2"] = u16(138);
    d["leaps"] = u16(140);
    d["hdop"] = f32(142);
    d["warning"] = u16(146);
    d["sensor_used"] = u16(148);
    static const char *const names4[] = {"gyro_x", "gyro_y", "gyro_z", "acc_x", "acc_y", "acc_z"};
    for (int i = 0; i < 6; ++i) d[names4[i]] = f32(150 + i * 4);
    if (size >= 214) {
        static const char *const names5[] = {
            "vacc_x", "vacc_y", "vacc_z", "vel_x", "vel_y", "vel_z",
            "pdop", "vdop", "tdop", "gdop"};
        for (int i = 0; i < 10; ++i) d[names5[i]] = f32(174 + i * 4);
    }
    return d;
}

int findStart(const QByteArray &buffer, int from = 0) {
    for (int i = from; i < buffer.size(); ++i) {
        if (buffer.at(i) == '$') return i;
        if (i + 3 < buffer.size()
            && uchar(buffer.at(i)) == 0xAA && uchar(buffer.at(i + 1)) == 0xCC
            && uchar(buffer.at(i + 2)) == 0x48 && uchar(buffer.at(i + 3)) == 0x43)
            return i;
    }
    return -1;
}

int findEnd(const QByteArray &buffer) {
    static const char hex[] = "0123456789abcdefABCDEF";
    for (int i = 0; i + 2 < buffer.size(); ++i) {
        if (buffer.at(i) == '*' && std::strchr(hex, buffer.at(i + 1))
            && std::strchr(hex, buffer.at(i + 2)))
            return i;
    }
    return -1;
}

int syncSuffix(const QByteArray &buffer) {
    static const uchar sync[] = {0xAA, 0xCC, 0x48, 0x43};
    for (int keep = 3; keep >= 1; --keep) {
        if (buffer.size() < keep) continue;
        bool match = true;
        for (int i = 0; i < keep; ++i)
            if (uchar(buffer.at(buffer.size() - keep + i)) != sync[i]) { match = false; break; }
        if (match) return keep;
    }
    return 0;
}

QJsonObject withAge(const Json &data, qint64 at, qint64 now, bool channelOk) {
    Json out = data;
    const qint64 age = qMax<qint64>(0, now - at);
    out["age_ms"] = double(age);
    out["valid"] = channelOk && age <= ValidWindowMs;
    return out;
}

} // namespace

Sv200::~Sv200() {
#ifdef Q_OS_LINUX
    if (fd >= 0) ::close(fd);
#endif
}

void Sv200::openBus(const QString &name) {
    channel = name;
#ifdef Q_OS_LINUX
    const int index = int(if_nametoindex(name.toLocal8Bit().constData()));
    if (!index) { error = "interface not found"; return; }
    fd = ::socket(PF_CAN, SOCK_RAW | SOCK_NONBLOCK | SOCK_CLOEXEC, CAN_RAW);
    if (fd < 0) { error = QString::fromLocal8Bit(std::strerror(errno)); return; }
    const can_filter filter{CanId, CAN_SFF_MASK};
    if (::setsockopt(fd, SOL_CAN_RAW, CAN_RAW_FILTER, &filter, sizeof(filter)) < 0) {
        error = QString::fromLocal8Bit(std::strerror(errno));
        ::close(fd);
        fd = -1;
        return;
    }
    sockaddr_can addr{};
    addr.can_family = AF_CAN;
    addr.can_ifindex = index;
    if (::bind(fd, reinterpret_cast<sockaddr *>(&addr), sizeof(addr)) < 0) {
        error = QString::fromLocal8Bit(std::strerror(errno));
        ::close(fd);
        fd = -1;
    }
#else
    error = "SocketCAN requires Linux";
#endif
}

void Sv200::poll(qint64 now) {
#ifdef Q_OS_LINUX
    if (fd < 0) return;
    for (int n = 0; n < 128; ++n) {
        can_frame frame{};
        const auto count = ::read(fd, &frame, sizeof(frame));
        if (count < 0) {
            if (errno != EAGAIN && errno != EWOULDBLOCK)
                error = QString::fromLocal8Bit(std::strerror(errno));
            break;
        }
        if (count != sizeof(frame)) break;
        ++received;
        if ((frame.can_id & CAN_EFF_FLAG) || (frame.can_id & (CAN_RTR_FLAG | CAN_ERR_FLAG))
            || (frame.can_id & CAN_SFF_MASK) != CanId || frame.can_dlc > 8)
            continue;
        error.clear();
        feed(QByteArray(reinterpret_cast<const char *>(frame.data), frame.can_dlc), now);
    }
#else
    Q_UNUSED(now)
#endif
}

void Sv200::feed(const QByteArray &data, qint64 now) {
    counters["frames"] += 1;
    if (lastFeedMs >= 0 && (now < lastFeedMs || now - lastFeedMs > GapMs)) {
        if (input.startsWith('$') || input.startsWith('\xAA')) counters["gap_reset"] += 1;
        input.clear();
    }
    lastFeedMs = now;
    input += data;
    while (!input.isEmpty()) {
        const int start = findStart(input);
        if (start < 0) {
            const int keep = syncSuffix(input);
            if (input.size() > keep) input.remove(0, input.size() - keep);
            break;
        }
        if (start > 0) input.remove(0, start);
        if (input.at(0) == '$') {
            const int next = findStart(input, 1);
            const int end = findEnd(input);
            if (next >= 0 && (end < 0 || next < end)) {
                counters["truncated"] += 1;
                ++invalid;
                input.remove(0, next);
                continue;
            }
            if (end < 0) {
                if (input.size() > 1024) {
                    counters["overlong"] += 1;
                    ++invalid;
                    input.remove(0, 1);
                    continue;
                }
                break;
            }
            const QByteArray body = input.mid(1, end - 1);
            bool hexOk = false;
            const int check = input.mid(end + 1, 2).toInt(&hexOk, 16);
            input.remove(0, end + 3);
            quint8 x = 0;
            for (char c : body) x ^= quint8(c);
            if (!hexOk || x != check) {
                counters["bad_xor"] += 1;
                ++invalid;
                continue;
            }
            bool valid = true;
            const Json event = parseAscii(body, valid);
            if (!valid) {
                counters["malformed"] += 1;
                ++invalid;
                continue;
            }
            if (event.isEmpty()) {
                counters["other_ascii"] += 1;
                continue;
            }
            Json stored = event;
            stored["checksum"] = "xor";
            const QString type = stored.value("type").toString();
            QString key;
            if (type == "RMC") key = "rmc";
            else if (type == "GGA") key = "gga";
            else if (type == "INSPVAXA") key = "inspvaxa";
            else if (type == "GSA") {
                const QString system = stored.value("system").toString();
                key = "gsa/" + (system.isEmpty() ? QString("-") : system);
            } else if (type == "GSV") {
                const QString header = stored.value("header").toString();
                const QString signal = stored.value("signal").isString()
                                           ? stored.value("signal").toString()
                                           : QString("-");
                key = "gsv/" + header + "/" + signal;
                GsvGroup group = gsvGroups.value(key);
                const int parts = stored.value("parts").toInt();
                const int part = stored.value("part").toInt();
                if (part == 1 || group.parts != parts || group.pages.isEmpty()
                    || group.pages.lastKey() >= part) {
                    group.pages.clear();
                    group.parts = parts;
                }
                if (stored.value("visible").isDouble())
                    group.visible = stored.value("visible").toInt();
                group.pages.insert(part, stored.value("satellites").toArray());
                gsvGroups.insert(key, group);
                bool complete = group.pages.size() == parts;
                stored["complete"] = complete;
                if (complete) {
                    Array all;
                    for (int i = 1; i <= parts; ++i)
                        for (auto value : group.pages.value(i)) all.append(value);
                    stored["all_satellites"] = all;
                }
            }
            if (!key.isEmpty()) {
                latest.insert(key, Event{now, stored});
                counters[type] += 1;
                lastValidMs = now;
            }
        } else {
            if (input.size() < 8) break;
            const int size = qFromLittleEndian<quint16>(
                reinterpret_cast<const uchar *>(input.constData() + 4));
            if (size < 174 || size > 1024) {
                counters["other_binary"] += 1;
                input.remove(0, 1);
                continue;
            }
            const int length = 26 + size;
            if (input.size() < length) break;
            const QByteArray packet = input.left(length);
            const QString mode = crcMode(packet);
            if (mode.isEmpty()) {
                counters["bad_crc"] += 1;
                ++invalid;
                input.remove(0, 1);
                continue;
            }
            input.remove(0, length);
            const Json event = parseBinary(packet, mode);
            latest.insert("ins", Event{now, event});
            counters["INSPVATZCB"] += 1;
            lastValidMs = now;
        }
    }
}

Json Sv200::state(qint64 now) const {
    const bool channelOk = error.isEmpty();
    const bool valid = channelOk && lastValidMs >= 0 && now - lastValidMs <= ValidWindowMs;
    Json out{{"channel", channel}, {"bound", fd >= 0}, {"error", error},
             {"rx", double(received)}, {"invalid", double(invalid)},
             {"valid", valid},
             {"age_ms", lastValidMs >= 0 ? double(qMax<qint64>(0, now - lastValidMs)) : -1.0},
             {"buffer_bytes", input.size()}};
    Json stats;
    for (auto it = counters.cbegin(); it != counters.cend(); ++it)
        stats[it.key()] = double(it.value());
    out["stats"] = stats;
    Json gsa, gsv;
    for (auto it = latest.cbegin(); it != latest.cend(); ++it) {
        const Json item = withAge(it->data, it->at, now, channelOk);
        if (it.key() == "ins") out["ins"] = item;
        else if (it.key() == "rmc") out["rmc"] = item;
        else if (it.key() == "gga") out["gga"] = item;
        else if (it.key() == "inspvaxa") out["inspvaxa"] = item;
        else if (it.key().startsWith("gsa/")) gsa[it.key().mid(4)] = item;
        else if (it.key().startsWith("gsv/")) gsv[it.key().mid(4)] = item;
    }
    if (!gsa.isEmpty()) out["gsa"] = gsa;
    if (!gsv.isEmpty()) out["gsv"] = gsv;
    return out;
}

QString Sv200::summary(qint64 now) const {
    if (channel.isEmpty()) return "not_configured";
    if (fd < 0) return error.isEmpty() ? "offline" : ("error: " + error);
    if (!error.isEmpty()) return "error: " + error;
    if (lastValidMs < 0) return "waiting";
    return now - lastValidMs <= ValidWindowMs ? "online" : "stale";
}
