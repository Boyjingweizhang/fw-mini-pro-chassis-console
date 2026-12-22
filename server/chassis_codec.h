#pragma once
#include <QtCore>

constexpr quint32 BodyCanId = 0x18C4D1D0;
constexpr quint32 SteerCanId = 0x18C4D2D0;
constexpr quint32 IoCanId = 0x18C4D7D0;

struct CanCommand {
    enum Family { Disabled, Body, Steer } family = Disabled;
    int gear = 0;
    double vx = 0.0, vy = 0.0, wz = 0.0; // Body (D1D0): m/s, m/s, deg/s
    double speed = 0.0, angle = 0.0;     // Steer (D2D0): m/s, deg
    quint32 canId() const;
    CanCommand zero() const;
    bool isZero() const;
};

CanCommand bodyCommand(int gear, double vx = 0, double wz = 0, double vy = 0);
CanCommand steerCommand(int gear, double speed = 0, double angle = 0);

// 7-byte little-endian payload + BCC byte.
QByteArray encodeCanCommand(const CanCommand &command, int counter);
QByteArray encodeIoCommand(int byte0, int byte1, int ratio, int counter);
