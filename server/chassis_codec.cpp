#include "chassis_codec.h"
#include <cmath>

quint32 CanCommand::canId() const {
    return family == Body ? BodyCanId : family == Steer ? SteerCanId : 0U;
}

CanCommand CanCommand::zero() const {
    CanCommand out = *this;
    out.vx = out.vy = out.wz = 0.0;
    out.speed = 0.0;
    // Wheel angle is intentionally preserved on zero-speed commands.
    return out;
}

bool CanCommand::isZero() const {
    if (family == Body)
        return vx == 0.0 && vy == 0.0 && wz == 0.0;
    if (family == Steer)
        return speed == 0.0;
    return true;
}

CanCommand bodyCommand(int gear, double vx, double wz, double vy) {
    CanCommand c;
    c.family = CanCommand::Body;
    c.gear = gear;
    c.vx = vx;
    c.wz = wz;
    c.vy = vy;
    return c;
}

CanCommand steerCommand(int gear, double speed, double angle) {
    CanCommand c;
    c.family = CanCommand::Steer;
    c.gear = gear;
    c.speed = speed;
    c.angle = angle;
    return c;
}

static bool putSigned16(quint64 &bits, double value, double scale, int shift) {
    const double scaled = std::nearbyint(value * scale);
    if (!std::isfinite(scaled) || scaled < -32768.0 || scaled > 32767.0)
        return false;
    bits |= (quint64(quint16(qint16(int(scaled))))) << shift;
    return true;
}

QByteArray encodeCanCommand(const CanCommand &command, int counter) {
    quint64 bits = quint64(command.gear & 15) | (quint64(counter & 15) << 52);
    if (command.family == CanCommand::Body) {
        putSigned16(bits, command.vx, 1000.0, 4);
        putSigned16(bits, command.wz, 100.0, 20);
        putSigned16(bits, command.vy, 1000.0, 36);
    } else if (command.family == CanCommand::Steer) {
        putSigned16(bits, command.speed, 1000.0, 4);
        putSigned16(bits, command.angle, 100.0, 20);
    }
    QByteArray payload(7, '\0');
    for (int i = 0; i < 7; ++i)
        payload[i] = char((bits >> (i * 8)) & 0xFF);
    quint8 check = 0;
    for (char b : payload) check ^= quint8(b);
    payload.append(char(check));
    return payload;
}

QByteArray encodeIoCommand(int byte0, int byte1, int ratio, int counter) {
    QByteArray data(8, '\0');
    data[0] = char(byte0 & 0xFF);
    data[1] = char(byte1 & 0xFF);
    data[2] = char(qBound(0, ratio, 100));
    data[6] = char((counter & 15) << 4);
    quint8 check = 0;
    for (int i = 0; i < 7; ++i) check ^= quint8(data[i]);
    data[7] = char(check);
    return data;
}
