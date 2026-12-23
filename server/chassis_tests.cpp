#include "motion.h"
#include <cmath>
#include <cstdio>

static int failures = 0;
#define CHECK(cond) do { \
    if (!(cond)) { \
        std::fprintf(stderr, "FAIL line %d: %s\n", __LINE__, #cond); \
        ++failures; \
    } \
} while (0)

struct Frame { quint32 id; QByteArray data; };

struct Fake {
    int bodyGear = 6, steerGear = 6;
    double vx = 0, vy = 0, wz = 0, steerSpeed = 0, steerAngle = 0;
    double fl = 0, fr = 0, rl = 0, rr = 0;
    double wheelSpeed = 0;
    bool bound = true, errorEmpty = true, bodyOk = true, ioOk = true;
    bool wheelsOk = true, anglesOk = true;
    bool remote = false, estop = false;
    int bumper = 0, charging = 0;
    bool lowPower = true, headlight = false, brakeLight = false, lightsMode = false;
    int turnLight = 0, lowRatio = 20;

    Json make() const {
        auto wheel = [&](const char *name) {
            return QPair<QString, Json>(name, Json{{"valid", wheelsOk}, {"speed_mps", wheelSpeed}});
        };
        Json st{
            {"bound", bound}, {"error", errorEmpty ? "" : "bus error"},
            {"body", Json{{"valid", bodyOk}, {"gear", bodyGear}, {"vx_mps", vx},
                          {"vy_mps", vy}, {"wz_dps", wz}, {"age_ms", 5}}},
            {"steer", Json{{"valid", true}, {"gear", steerGear}, {"speed_mps", steerSpeed},
                           {"angle_deg", steerAngle}, {"age_ms", 5}}},
            {"io", Json{{"valid", ioOk}, {"bumper", bumper}, {"estop", estop},
                        {"remote", remote}, {"charging", charging},
                        {"lights_mode", lightsMode}, {"low_power", lowPower},
                        {"headlight", headlight}, {"turn_light", turnLight},
                        {"brake_light", brakeLight}, {"low_ratio", lowRatio}, {"age_ms", 5}}},
            {"front", Json{{"valid", anglesOk}, {"left_deg", fl}, {"right_deg", fr}, {"age_ms", 5}}},
            {"rear", Json{{"valid", anglesOk}, {"left_deg", rl}, {"right_deg", rr}, {"age_ms", 5}}},
            {"valid", bodyOk && ioOk}
        };
        st[wheel("LF").first] = wheel("LF").second;
        st[wheel("LR").first] = wheel("LR").second;
        st[wheel("RR").first] = wheel("RR").second;
        st[wheel("RF").first] = wheel("RF").second;
        return st;
    }
};

static quint64 littleBits(const QByteArray &d) {
    quint64 bits = 0;
    for (int i = 0; i < 7; ++i) bits |= quint64(quint8(d.at(i))) << (i * 8);
    return bits;
}

static qint16 signed16(quint64 bits, int shift) {
    return qint16((bits >> shift) & 0xFFFF);
}

struct DecodedBody {
    int gear = 0, counter = 0;
    double vx = 0, vy = 0, wz = 0;
};

static DecodedBody decodeBody(const Frame &f) {
    DecodedBody out;
    const quint64 bits = littleBits(f.data);
    out.gear = int(bits & 15);
    out.counter = int((bits >> 52) & 15);
    out.vx = signed16(bits, 4) / 1000.0;
    out.wz = signed16(bits, 20) / 100.0;
    out.vy = signed16(bits, 36) / 1000.0;
    return out;
}

static bool bccOk(const QByteArray &d) {
    if (d.size() != 8) return false;
    quint8 x = 0;
    for (char c : d) x ^= quint8(c);
    return x == 0;
}

static void testCodec() {
    CHECK(encodeCanCommand(bodyCommand(6, 0.5, -25, 0), 1).toHex() == "461fc0630f0010e5");
    CHECK(encodeCanCommand(bodyCommand(8, 0.3, 0, -0.3), 4).toHex() == "c812000040ed4f38");
    CHECK(encodeCanCommand(steerCommand(5, 0.3, -45), 1).toHex() == "c512c0e60e0010ef");
    CHECK(encodeCanCommand(steerCommand(7, -0.5, 30), 4).toHex() == "c7e08fbb00004053");
    CHECK(encodeIoCommand(0x02, 0, 0, 0).toHex() == "0200000000000002");
    CHECK(encodeIoCommand(0x02, 0, 0, 1).toHex() == "0200000000001012");
    CHECK(encodeIoCommand(0x00, 0, 0, 2).toHex() == "0000000000002020");
    CHECK(encodeIoCommand(0x00, 0, 0, 3).toHex() == "0000000000003030");
    CHECK(encodeCanCommand(bodyCommand(6, 0.5, -25, 0), 16)
          == encodeCanCommand(bodyCommand(6, 0.5, -25, 0), 0));
}

static void testAuxiliaryFeedback() {
    Chassis c;
    c.ingestFrame(0x18C4E1EF, QByteArray::fromHex("4d0a92ff680690d4"), 1000);
    c.ingestFrame(0x18C4E2EF, QByteArray::fromHex("550000e00bbe9090"), 1000);
    c.ingestFrame(0x18C4E3EF, QByteArray::fromHex("000000000000f0f0"), 1000);
    c.ingestFrame(0x18C4E4EF, QByteArray::fromHex("fa3f011470fff0af"), 1000);
    c.ingestFrame(0x18C4EAEF, QByteArray::fromHex("000000000000e0e0"), 1000);
    Json s = c.state(1010);
    const Json batt = s.value("battery").toObject();
    CHECK(batt.value("valid").toBool());
    CHECK(std::abs(batt.value("voltage_v").toDouble() - 26.37) < 1e-6);
    CHECK(std::abs(batt.value("current_a").toDouble() + 1.10) < 1e-6);
    CHECK(std::abs(batt.value("remaining_ah").toDouble() - 16.40) < 1e-6);
    CHECK(batt.value("counter").toInt() == 9);
    const Json flags = s.value("battery_flags").toObject();
    CHECK(flags.value("valid").toBool());
    CHECK(flags.value("soc_percent").toInt() == 85);
    CHECK(std::abs(flags.value("max_temp_c").toDouble() - 19.0) < 1e-6);
    CHECK(std::abs(flags.value("min_temp_c").toDouble() - 19.0) < 1e-6);
    CHECK(!flags.value("charging").toBool());
    CHECK(!flags.value("cell_overvoltage_protection").toBool());
    const Json drive = s.value("drive_motor_current").toObject();
    CHECK(drive.value("valid").toBool());
    CHECK(drive.value("left_front_a").toDouble() == 0);
    const Json steer = s.value("steer_motor_current").toObject();
    CHECK(steer.value("valid").toBool());
    CHECK(std::abs(steer.value("left_front_a").toDouble() + 0.6) < 1e-6);
    CHECK(std::abs(steer.value("left_rear_a").toDouble() - 1.9) < 1e-6);
    CHECK(std::abs(steer.value("right_front_a").toDouble() - 2.0) < 1e-6);
    CHECK(std::abs(steer.value("right_rear_a").toDouble() + 0.9) < 1e-6);
    CHECK(!steer.value("left_front_stall").toBool());
    const Json fault = s.value("fault").toObject();
    CHECK(fault.value("valid").toBool());
    CHECK(fault.value("level").toInt() == 0);
    CHECK(fault.value("component").toInt() == 0);
    CHECK(fault.value("code").toInt() == 0);
    CHECK(s.value("valid").toBool() == false);

    // Bad BCC drops the affected sample instead of exposing stale/corrupt values.
    c.ingestFrame(0x18C4E1EF, QByteArray::fromHex("4d0a92ff68069000"), 1020);
    s = c.state(1030);
    CHECK(!s.contains("battery"));
    CHECK(s.value("invalid").toInt() == 1);
    // A frame older than 150 ms is marked invalid but remains available with its age.
    s = c.state(1200);
    CHECK(!s.value("battery_flags").toObject().value("valid").toBool());
}

static void testDisabled() {
    Fake f;
    QElapsedTimer clock;
    clock.start();
    ChassisControl off([&](qint64) { return f.make(); },
                       [](quint32, const QByteArray &) { return true; },
                       clock, false, false);
    Json r = off.startAction("a", "chassis.velocity", Json{{"vx_mps", 0.2}}, 0, 0);
    CHECK(!r.value("ok").toBool() && r.value("error").toString() == "NOT_ENABLED");
    r = off.unlock(0);
    CHECK(!r.value("ok").toBool() && r.value("error").toString() == "NOT_ENABLED");
    CHECK(off.state(0).value("enabled").toBool() == false);
}

static void testValidationAndSafety() {
    Fake f;
    QElapsedTimer clock;
    clock.start();
    ChassisControl ctl([&](qint64) { return f.make(); },
                       [](quint32, const QByteArray &) { return true; },
                       clock, true, false);
    CHECK(ctl.startAction("x", "chassis.velocity", Json{{"vx_mps", 0.5}}, 0, 0)
              .value("error").toString() == "INVALID_PARAM");
    CHECK(ctl.startAction("x", "chassis.velocity", Json{{"vx_mps", 0.1}, {"wz_dps", 5}, {"vy_mps", 0.1}}, 0, 0)
              .value("error").toString() == "INVALID_PARAM");
    CHECK(ctl.startAction("x", "chassis.velocity", Json{{"vx_mps", 0}}, 0, 0)
              .value("error").toString() == "INVALID_PARAM");
    CHECK(ctl.startAction("x", "chassis.steering", Json{{"gear", "crab"}, {"speed_mps", 0}, {"angle_deg", 0}}, 0, 0)
              .value("error").toString() == "INVALID_PARAM");
    CHECK(ctl.startAction("x", "chassis.steering", Json{{"gear", "bad"}, {"speed_mps", 0.1}}, 0, 0)
              .value("error").toString() == "INVALID_PARAM");

    f.remote = true;
    CHECK(ctl.startAction("x", "chassis.velocity", Json{{"vx_mps", 0.1}}, 0, 0)
              .value("error").toString() == "REMOTE_OVERRIDE");
    f.remote = false;
    f.estop = true;
    CHECK(ctl.startAction("x", "chassis.velocity", Json{{"vx_mps", 0.1}}, 0, 0)
              .value("error").toString() == "SAFETY_INHIBITED");
    f.estop = false;
    f.bodyOk = false;
    CHECK(ctl.startAction("x", "chassis.velocity", Json{{"vx_mps", 0.1}}, 0, 0)
              .value("error").toString() == "STALE_FEEDBACK");
    f.bodyOk = true;
    f.vx = 0.05;
    CHECK(ctl.startAction("x", "chassis.velocity", Json{{"vx_mps", 0.1}}, 0, 0)
              .value("error").toString() == "NOT_STOPPED");
    f.vx = 0;
    f.fl = 10;
    CHECK(ctl.startAction("x", "chassis.velocity", Json{{"vx_mps", 0.1}}, 0, 0)
              .value("error").toString() == "WHEELS_NOT_ALIGNED");
    f.fl = 0;
}

static void testVelocitySafetyAndLease() {
    Fake f;
    QList<Frame> frames;
    QElapsedTimer clock;
    clock.start();
    ChassisControl ctl([&](qint64) { return f.make(); },
                       [&](quint32 id, const QByteArray &data) {
                           frames.append(Frame{id, data});
                           return true;
                       }, clock, true, false);

    qint64 now = 0;
    CHECK(ctl.startAction("a1", "chassis.velocity", Json{{"vx_mps", 0.2}}, 0, now)
              .value("ok").toBool());
    CHECK(ctl.startAction("busy", "chassis.velocity", Json{{"vx_mps", 0.1}}, 0, now)
              .value("error").toString() == "BUSY");
    for (; now <= 1500; now += 20) {
        if (now % 100 == 0) CHECK(ctl.keepaliveAction("a1", now));
        ctl.step(now);
    }
    CHECK(!frames.isEmpty());
    for (const auto &fr : frames) {
        CHECK(fr.id == BodyCanId);
        CHECK(bccOk(fr.data));
    }
    const DecodedBody last = decodeBody(frames.last());
    CHECK(last.gear == 6);
    CHECK(std::abs(last.vx - 0.2) < 0.002);
    for (int i = 1; i < frames.size(); ++i) {
        const int prev = int((littleBits(frames.at(i - 1).data) >> 52) & 15);
        const int cur = int((littleBits(frames.at(i).data) >> 52) & 15);
        CHECK(cur == ((prev + 1) & 15));
    }

    // Lease expiry drives the stop ramp, then reports expired.
    qint64 stopStart = now;
    for (; now <= stopStart + 2500 && ctl.doneReason("a1").isEmpty(); now += 20) ctl.step(now);
    CHECK(ctl.doneReason("a1") == "expired");
    CHECK(std::abs(decodeBody(frames.last()).vx) < 0.0001);
    const int doneCount = frames.size();
    ctl.step(now + 100);
    CHECK(frames.size() == doneCount);
    ctl.clearAction("a1");
    CHECK(ctl.doneReason("a1").isEmpty());

    // Remote takeover must immediately stop transmission without fighting remote.
    now = 5000;
    frames.clear();
    CHECK(ctl.startAction("a2", "chassis.velocity", Json{{"vx_mps", 0.2}}, 0, now)
              .value("ok").toBool());
    for (; now <= 5400; now += 20) {
        if (now % 100 == 0) CHECK(ctl.keepaliveAction("a2", now));
        ctl.step(now);
    }
    const int beforeRemote = frames.size();
    f.remote = true;
    ctl.step(now);
    CHECK(frames.size() == beforeRemote);
    CHECK(ctl.doneReason("a2") == "remote_override");
    ctl.clearAction("a2");
    f.remote = false;

    // Emergency stop / bumper inhibit enters the stop ramp and finishes with safety_inhibited.
    now = 10000;
    frames.clear();
    CHECK(ctl.startAction("a3", "chassis.velocity", Json{{"vx_mps", 0.2}}, 0, now)
              .value("ok").toBool());
    for (; now <= 10400; now += 20) {
        if (now % 100 == 0) CHECK(ctl.keepaliveAction("a3", now));
        ctl.step(now);
    }
    f.estop = true;
    for (; now <= 13500 && ctl.doneReason("a3").isEmpty(); now += 20) ctl.step(now);
    CHECK(ctl.doneReason("a3") == "safety_inhibited");
    CHECK(std::abs(decodeBody(frames.last()).vx) < 0.0001);
    ctl.clearAction("a3");
    f.estop = false;

    // Missing body feedback never claims a confirmed stop and stops output.
    now = 20000;
    frames.clear();
    CHECK(ctl.startAction("a4", "chassis.velocity", Json{{"vx_mps", 0.2}}, 0, now)
              .value("ok").toBool());
    for (; now <= 20400; now += 20) {
        if (now % 100 == 0) CHECK(ctl.keepaliveAction("a4", now));
        ctl.step(now);
    }
    f.bodyOk = false;
    const int beforeLost = frames.size();
    for (; now <= 22000 && ctl.doneReason("a4").isEmpty(); now += 20) ctl.step(now);
    CHECK(ctl.doneReason("a4") == "feedback_lost");
    CHECK(frames.size() == beforeLost);
    ctl.clearAction("a4");
    f.bodyOk = true;

    // UPDATE is restricted to the same gear/family and aligned direction.
    now = 30000;
    frames.clear();
    CHECK(ctl.startAction("a5", "chassis.velocity", Json{{"vx_mps", 0.2}}, 0, now)
              .value("ok").toBool());
    for (; now <= 30400; now += 20) {
        if (now % 100 == 0) CHECK(ctl.keepaliveAction("a5", now));
        ctl.step(now);
    }
    CHECK(ctl.updateAction("a5", Json{{"vx_mps", 0.1}}, now).value("ok").toBool());
    CHECK(ctl.updateAction("a5", Json{{"vx_mps", 0.1}, {"vy_mps", 0.05}}, now)
              .value("error").toString() == "INVALID_PARAM");
    for (; now <= 30800; now += 20) {
        if (now % 100 == 0) CHECK(ctl.keepaliveAction("a5", now));
        ctl.step(now);
    }
    CHECK(std::abs(decodeBody(frames.last()).vx - 0.1) < 0.002);
    CHECK(ctl.requestStopAction("a5", "stopped", now).value("ok").toBool());
    for (; now <= 34000 && ctl.doneReason("a5").isEmpty(); now += 20) ctl.step(now);
    CHECK(ctl.doneReason("a5") == "stopped");
    ctl.clearAction("a5");
}

static void testSteeringAndCrabPrepare() {
    Fake f;
    QList<Frame> frames;
    QElapsedTimer clock;
    clock.start();
    ChassisControl ctl([&](qint64) { return f.make(); },
                       [&](quint32 id, const QByteArray &data) {
                           frames.append(Frame{id, data});
                           return true;
                       }, clock, true, false);

    // D2D0 steering performs zero-speed alignment before running.
    f.steerGear = 1;
    qint64 now = 0;
    CHECK(ctl.startAction("s1", "chassis.steering",
                          Json{{"gear", "crab"}, {"speed_mps", 0.1}, {"angle_deg", 90}}, 0, now)
              .value("ok").toBool());
    ctl.step(now);
    CHECK(!frames.isEmpty() && frames.last().id == SteerCanId);
    CHECK((quint8(frames.last().data.at(0)) & 15) == 7);
    CHECK(std::abs(signed16(littleBits(frames.last().data), 4)) == 0);
    f.steerGear = 7;
    f.fl = f.fr = f.rl = f.rr = 90;
    for (; now <= 1200; now += 20) {
        if (now % 100 == 0) CHECK(ctl.keepaliveAction("s1", now));
        ctl.step(now);
    }
    const quint64 bits = littleBits(frames.last().data);
    CHECK(std::abs(signed16(bits, 4) / 1000.0 - 0.1) < 0.002);
    CHECK(std::abs(signed16(bits, 20) / 100.0 - 90.0) < 0.02);
    CHECK(ctl.requestStopAction("s1", "stopped", now).value("ok").toBool());
    for (; now <= 2200 && ctl.doneReason("s1").isEmpty(); now += 20) ctl.step(now);
    CHECK(ctl.doneReason("s1") == "stopped");
    ctl.clearAction("s1");
    f.steerGear = 6;
    f.fl = f.fr = f.rl = f.rr = 0;

    // D1D0 crab (08) zero-speed switches gear first; direction must be confirmed after nonzero request.
    frames.clear();
    now = 5000;
    f.bodyGear = 1;
    CHECK(ctl.startAction("c1", "chassis.velocity",
                          Json{{"vx_mps", 0}, {"vy_mps", 0.1}, {"wz_dps", 0}}, 0, now)
              .value("ok").toBool());
    ctl.step(now);
    CHECK(frames.size() == 1);
    CHECK(decodeBody(frames.last()).gear == 8);
    CHECK(decodeBody(frames.last()).vx == 0 && decodeBody(frames.last()).vy == 0);
    f.bodyGear = 8;
    f.fl = f.fr = f.rl = f.rr = 0; // nonzero 08 request is still establishing direction
    for (; now <= 5600; now += 20) {
        if (now % 100 == 0) CHECK(ctl.keepaliveAction("c1", now));
        ctl.step(now);
    }
    f.fl = f.fr = f.rl = f.rr = 90;
    for (; now <= 6500; now += 20) {
        if (now % 100 == 0) CHECK(ctl.keepaliveAction("c1", now));
        ctl.step(now);
    }
    const DecodedBody crab = decodeBody(frames.last());
    CHECK(crab.gear == 8);
    CHECK(std::abs(crab.vy - 0.1) < 0.002);
    CHECK(ctl.requestStopAction("c1", "stopped", now).value("ok").toBool());
    for (; now <= 8000 && ctl.doneReason("c1").isEmpty(); now += 20) ctl.step(now);
    CHECK(ctl.doneReason("c1") == "stopped");
    ctl.clearAction("c1");
}

static void testCenterRotation() {
    Fake f;
    QList<Frame> frames;
    QElapsedTimer clock;
    clock.start();
    ChassisControl ctl([&](qint64) { return f.make(); },
                       [&](quint32 id, const QByteArray &data) {
                           frames.append(Frame{id, data});
                           return true;
                       }, clock, true, false);

    // Wheels may already be angled for in-place rotation; gear 06 + nonzero
    // yaw must be accepted and must not stop on wheel-angle change.
    f.bodyGear = 1;
    f.fl = 52.12; f.fr = -52.13; f.rl = -52.13; f.rr = 52.11;
    qint64 now = 1000;
    CHECK(ctl.startAction("rot", "chassis.velocity",
                          Json{{"vx_mps", 0}, {"vy_mps", 0}, {"wz_dps", 10}}, 0, now)
              .value("ok").toBool());
    ctl.step(now);
    f.bodyGear = 6;
    for (; now <= 1800; now += 20) {
        if (now % 100 == 0) CHECK(ctl.keepaliveAction("rot", now));
        ctl.step(now);
    }
    CHECK(!frames.isEmpty());
    for (const auto &fr : frames) CHECK(fr.id == BodyCanId && bccOk(fr.data));
    const DecodedBody atSpeed = decodeBody(frames.last());
    CHECK(atSpeed.gear == 6);
    CHECK(std::abs(atSpeed.wz - 10.0) < 0.02);
    CHECK(ctl.requestStopAction("rot", "stopped", now).value("ok").toBool());
    for (; now <= 5000 && ctl.doneReason("rot").isEmpty(); now += 20) ctl.step(now);
    CHECK(ctl.doneReason("rot") == "stopped");
    CHECK(std::abs(decodeBody(frames.last()).wz) < 0.0001);
    ctl.clearAction("rot");
}

static void testJobs() {
    Fake f;
    QList<Frame> frames;
    QElapsedTimer clock;
    clock.start();
    ChassisControl ctl([&](qint64) { return f.make(); },
                       [&](quint32 id, const QByteArray &data) {
                           frames.append(Frame{id, data});
                           return true;
                       }, clock, true, true);

    // Unlock: four IO frames, 20 ms apart, falling edge on bit 1, preserving other flags.
    CHECK(ctl.unlock(1000).value("ok").toBool());
    for (qint64 now = 1000; now <= 1120; now += 20) ctl.step(now);
    auto lastJob = ctl.state(1120).value("last_job").toObject();
    CHECK(lastJob.value("ok").toBool());
    CHECK(lastJob.value("job").toString() == "unlock");
    CHECK(lastJob.value("reason").toString() == "unlock_sequence_sent");
    CHECK(frames.size() == 4);
    const int expectedByte0[4] = {0x06, 0x06, 0x04, 0x04};
    for (int i = 0; i < frames.size(); ++i) {
        CHECK(frames.at(i).id == IoCanId);
        CHECK(bccOk(frames.at(i).data));
        CHECK(quint8(frames.at(i).data.at(0)) == expectedByte0[i]);
        CHECK(quint8(frames.at(i).data.at(1)) == 0);
        CHECK(quint8(frames.at(i).data.at(2)) == 20);
        CHECK(((quint8(frames.at(i).data.at(6)) >> 4) & 15) == i + 1);
    }

    // Park: body gear 1 zero command until feedback confirms gear 1 and stopped.
    frames.clear();
    CHECK(ctl.park(2000).value("ok").toBool());
    ctl.step(2000);
    CHECK(frames.size() == 1 && frames.at(0).id == BodyCanId);
    CHECK(decodeBody(frames.at(0)).gear == 1);
    CHECK(decodeBody(frames.at(0)).vx == 0);
    f.bodyGear = 1;
    for (qint64 now = 2020; now <= 2400; now += 20) ctl.step(now);
    lastJob = ctl.state(2400).value("last_job").toObject();
    CHECK(lastJob.value("ok").toBool() && lastJob.value("reason").toString() == "parked");
    f.bodyGear = 6;

    // Pre-steer zero-speed crab 90 degrees until wheels and gear confirm.
    frames.clear();
    f.steerGear = 1;
    CHECK(ctl.preSteer("crab", 90, 3000).value("ok").toBool());
    ctl.step(3000);
    CHECK(frames.size() == 1 && frames.at(0).id == SteerCanId);
    CHECK((quint8(frames.at(0).data.at(0)) & 15) == 7);
    f.steerGear = 7;
    f.fl = f.fr = f.rl = f.rr = 90;
    for (qint64 now = 3020; now <= 3400; now += 20) ctl.step(now);
    lastJob = ctl.state(3400).value("last_job").toObject();
    CHECK(lastJob.value("ok").toBool() && lastJob.value("reason").toString() == "pre_steer_aligned");
    f.fl = f.fr = f.rl = f.rr = 0;
    f.steerGear = 6;

    // Restricted raw CAN: allow list only, single queued frame, safety-gated.
    frames.clear();
    CHECK(ctl.rawCan(0x123, QByteArray(8, '\0'), 4000).value("error").toString() == "RAW_ID_NOT_ALLOWED");
    const QByteArray raw = QByteArray::fromHex("461fc0630f0010e5");
    CHECK(ctl.rawCan(BodyCanId, raw, 4000).value("ok").toBool());
    ctl.step(4000);
    CHECK(frames.size() == 1 && frames.at(0).id == BodyCanId && frames.at(0).data == raw);
    CHECK(ctl.state(4000).value("last_job").toObject().value("reason").toString() == "raw_sent");

    ChassisControl noRaw([&](qint64) { return f.make(); },
                         [](quint32, const QByteArray &) { return true; },
                         clock, true, false);
    CHECK(noRaw.rawCan(BodyCanId, raw, 5000).value("error").toString() == "RAW_DISABLED");
    CHECK(ctl.stop(6000).value("ok").toBool());
}

int main() {
    testCodec();
    testAuxiliaryFeedback();
    testDisabled();
    testValidationAndSafety();
    testVelocitySafetyAndLease();
    testSteeringAndCrabPrepare();
    testCenterRotation();
    testJobs();
    if (failures) {
        std::fprintf(stderr, "%d check(s) failed\n", failures);
        return 1;
    }
    std::printf("chassis_tests: codec vectors, safety interlocks, lease/stop and jobs passed\n");
    return 0;
}
