#include "motion.h"
#include <cmath>

namespace {

constexpr double StopMps = 0.010;
constexpr double StopDps = 0.50;
constexpr double AngleTol = 2.0;
constexpr qint64 LeaseMs = 300;
constexpr qint64 PrepareTimeoutMs = 2000;
constexpr qint64 StopTimeoutMs = 3000;

bool readNumber(const Json &args, const char *key, double defaultValue, double &out,
                bool &present) {
    present = args.contains(key);
    if (!present) { out = defaultValue; return true; }
    const auto value = args.value(key);
    if (!value.isDouble() || !std::isfinite(value.toDouble())) return false;
    out = value.toDouble();
    return true;
}

} // namespace

Json ChassisControl::parseCommand(const QString &name, const Json &args,
                                  CanCommand &out, QString &errorCode) {
    const QStringList allowedKeys = name == "chassis.velocity"
        ? QStringList{"vx_mps", "vy_mps", "wz_dps"}
        : QStringList{"gear", "speed_mps", "angle_deg"};
    for (auto it = args.begin(); it != args.end(); ++it)
        if (!allowedKeys.contains(it.key())) {
            errorCode = "INVALID_PARAM";
            return fail(errorCode);
        }
    if (name == "chassis.velocity") {
        double vx = 0, vy = 0, wz = 0;
        bool p1 = false, p2 = false, p3 = false;
        if (!readNumber(args, "vx_mps", 0, vx, p1)
            || !readNumber(args, "vy_mps", 0, vy, p2)
            || !readNumber(args, "wz_dps", 0, wz, p3)) {
            errorCode = "INVALID_PARAM";
            return fail(errorCode);
        }
        if (std::abs(vx) > 0.300001 || std::abs(vy) > 0.300001 || std::abs(wz) > 30.0001
            || (vy != 0.0 && wz != 0.0) || std::hypot(vx, vy) > 0.300001
            || (vx == 0.0 && vy == 0.0 && wz == 0.0)) {
            errorCode = "INVALID_PARAM";
            return fail(errorCode);
        }
        out = bodyCommand(vy != 0.0 ? 8 : 6, vx, wz, vy);
        return ok();
    }
    if (name == "chassis.steering") {
        QString gear = "crab";
        if (args.contains("gear")) {
            if (!args.value("gear").isString()) {
                errorCode = "INVALID_PARAM";
                return fail(errorCode);
            }
            gear = args.value("gear").toString();
        }
        if (gear != "4t4d" && gear != "crab") {
            errorCode = "INVALID_PARAM";
            return fail(errorCode);
        }
        double speed = 0, angle = 0;
        bool p1 = false, p2 = false;
        if (!readNumber(args, "speed_mps", 0, speed, p1)
            || !readNumber(args, "angle_deg", 0, angle, p2)
            || std::abs(speed) > 0.300001 || std::abs(angle) > 90.0001 || speed == 0.0) {
            errorCode = "INVALID_PARAM";
            return fail(errorCode);
        }
        out = steerCommand(gear == "4t4d" ? 5 : 7, speed, angle);
        return ok();
    }
    errorCode = "INVALID_STEP";
    return fail(errorCode);
}

ChassisControl::Feedback ChassisControl::feedbackFrom(const Json &state) {
    Feedback f;
    f.bound = state.value("bound").toBool();
    f.errorEmpty = state.value("error").toString().isEmpty();
    const auto body = state.value("body").toObject();
    const auto steer = state.value("steer").toObject();
    const auto io = state.value("io").toObject();
    const auto front = state.value("front").toObject();
    const auto rear = state.value("rear").toObject();
    f.bodyOk = body.value("valid").toBool();
    f.bodyGear = body.value("gear").toInt();
    f.vx = body.value("vx_mps").toDouble();
    f.vy = body.value("vy_mps").toDouble();
    f.wz = body.value("wz_dps").toDouble();
    f.ioOk = io.value("valid").toBool();
    f.remote = io.value("remote").toBool();
    f.estop = io.value("estop").toBool();
    f.bumper = io.value("bumper").toInt() != 0;
    f.charging = io.value("charging").toInt() != 0;
    f.lightsMode = io.value("lights_mode").toBool();
    f.lowPower = io.value("low_power").toBool();
    f.headlight = io.value("headlight").toBool();
    f.turnLight = io.value("turn_light").toInt();
    f.brakeLight = io.value("brake_light").toBool();
    f.lowRatio = qBound(0, io.value("low_ratio").toInt(), 100);
    f.steerGear = steer.value("gear").toInt();
    f.steerAngle = steer.value("angle_deg").toDouble();
    f.anglesOk = front.value("valid").toBool() && rear.value("valid").toBool();
    f.frontLeft = front.value("left_deg").toDouble();
    f.frontRight = front.value("right_deg").toDouble();
    f.rearLeft = rear.value("left_deg").toDouble();
    f.rearRight = rear.value("right_deg").toDouble();
    static const char *const wheelNames[] = {"LF", "LR", "RR", "RF"};
    f.wheelsOk = true;
    for (int i = 0; i < 4; ++i) {
        const auto wheel = state.value(wheelNames[i]).toObject();
        if (!wheel.value("valid").toBool()) f.wheelsOk = false;
        f.wheelSpeed[i] = wheel.value("speed_mps").toDouble();
    }
    f.allOk = f.bound && f.errorEmpty && f.bodyOk && f.ioOk && f.wheelsOk && f.anglesOk;
    f.stopped = f.bodyOk && f.wheelsOk
                && std::abs(f.vx) <= StopMps && std::abs(f.vy) <= StopMps
                && std::abs(f.wz) <= StopDps
                && std::abs(f.wheelSpeed[0]) <= StopMps && std::abs(f.wheelSpeed[1]) <= StopMps
                && std::abs(f.wheelSpeed[2]) <= StopMps && std::abs(f.wheelSpeed[3]) <= StopMps;
    return f;
}

bool ChassisControl::safeFlags(const Feedback &f) {
    return f.errorEmpty && !f.remote && !f.estop && !f.bumper && !f.charging;
}

bool ChassisControl::resting(const Feedback &f) {
    return f.stopped;
}

bool ChassisControl::alignedStraight(const Feedback &f) {
    if (!f.anglesOk) return false;
    return std::abs(f.frontLeft) <= AngleTol && std::abs(f.frontRight) <= AngleTol
           && std::abs(f.rearLeft) <= AngleTol && std::abs(f.rearRight) <= AngleTol;
}

bool ChassisControl::alignedCrab(const Feedback &f, double angleDeg) {
    if (!f.anglesOk) return false;
    auto error = [angleDeg](double angle) {
        double e = std::fmod(angle - angleDeg + 90.0, 180.0);
        if (e < 0) e += 180.0;
        return std::abs(e - 90.0);
    };
    return error(f.frontLeft) <= AngleTol && error(f.frontRight) <= AngleTol
           && error(f.rearLeft) <= AngleTol && error(f.rearRight) <= AngleTol;
}

bool ChassisControl::alignedSteer(const Feedback &f, const CanCommand &cmd) {
    if (cmd.gear == 5) {
        return (f.steerGear == 5 || f.steerGear == 6)
               && std::abs(f.steerAngle - cmd.angle) <= AngleTol;
    }
    if (cmd.gear == 7) {
        if (f.steerGear != 7 || !f.anglesOk) return false;
        return std::abs(f.frontLeft - cmd.angle) <= AngleTol
               && std::abs(f.frontRight - cmd.angle) <= AngleTol
               && std::abs(f.rearLeft - cmd.angle) <= AngleTol
               && std::abs(f.rearRight - cmd.angle) <= AngleTol;
    }
    return false;
}

bool ChassisControl::gearMatches(const Feedback &f, const CanCommand &cmd) {
    if (cmd.family == CanCommand::Body) return f.bodyOk && f.bodyGear == cmd.gear;
    if (cmd.family == CanCommand::Steer) {
        if (cmd.gear == 5) return f.steerGear == 5 || f.steerGear == 6;
        if (cmd.gear == 7) return f.steerGear == 7;
    }
    return false;
}

double ChassisControl::crabDirection(double vx, double vy) {
    constexpr double Pi = 3.14159265358979323846;
    double angle = std::atan2(vy, vx) * 180.0 / Pi;
    if (angle > 90.0) angle -= 180.0;
    else if (angle < -90.0) angle += 180.0;
    return angle;
}

bool ChassisControl::preparedFor(const Feedback &f, const CanCommand &cmd) {
    if (!f.stopped || !gearMatches(f, cmd)) return false;
    if (cmd.family == CanCommand::Body) {
        if (cmd.gear == 8) return true; // 08 zero vector cannot command wheel direction
        // In 4T4D rotation the controller commands wheel angles itself; only
        // pure straight motion requires pre-aligned wheels.
        return cmd.wz != 0.0 || alignedStraight(f);
    }
    return alignedSteer(f, cmd);
}

bool ChassisControl::holdingTarget(const Feedback &f, const CanCommand &cmd) {
    if (!gearMatches(f, cmd)) return false;
    if (cmd.family == CanCommand::Body) {
        if (cmd.gear == 8) return alignedCrab(f, crabDirection(cmd.vx, cmd.vy));
        // A nonzero yaw request makes the chassis steer its wheels through the
        // turn; do not treat the resulting wheel angles as a deviation.
        return cmd.wz != 0.0 || alignedStraight(f);
    }
    return alignedSteer(f, cmd);
}

QString ChassisControl::phaseName(Phase phase) {
    switch (phase) {
    case Idle: return "idle";
    case ActionPrepare: return "action_prepare";
    case ActionRun: return "action_run";
    case ActionStopping: return "action_stopping";
    case JobUnlock: return "job_unlock";
    case JobPark: return "job_park";
    case JobPreSteer: return "job_pre_steer";
    case JobRaw: return "job_raw";
    }
    return "unknown";
}

Json ChassisControl::commandJson(const CanCommand &cmd) {
    if (cmd.family == CanCommand::Body)
        return Json{{"family", "body"}, {"gear", cmd.gear}, {"vx_mps", cmd.vx},
                    {"vy_mps", cmd.vy}, {"wz_dps", cmd.wz}};
    if (cmd.family == CanCommand::Steer)
        return Json{{"family", "steer"}, {"gear", cmd.gear},
                    {"speed_mps", cmd.speed}, {"angle_deg", cmd.angle}};
    return Json{{"family", "none"}};
}

double ChassisControl::smoothStep(double t) {
    t = qBound(0.0, t, 1.0);
    return t * t * (3.0 - 2.0 * t);
}

ChassisControl::ChassisControl(StateFn readState, SendFn sendFrame, const QElapsedTimer &clock,
                               bool enableTx, bool enableRaw)
    : readState(std::move(readState)), sendFrame(std::move(sendFrame)), clock(clock),
      txEnabled(enableTx), rawTxEnabled(enableRaw) {}

ChassisControl::~ChassisControl() {
    quitFlag.store(true);
    if (isRunning()) wait(2000);
}

void ChassisControl::run() {
    qint64 next = clock.elapsed();
    while (!quitFlag.load()) {
        step(clock.elapsed());
        next += 20;
        const qint64 delay = next - clock.elapsed();
        if (delay > 0) QThread::msleep(quint32(qMin<qint64>(delay, 20)));
        else next = clock.elapsed();
    }
}

void ChassisControl::updatePublicLocked(const Feedback &f) {
    lastAllOk = f.allOk;
    lastStopped = f.stopped;
    lastRemote = f.remote;
    lastEstop = f.estop;
    lastBumper = f.bumper;
    lastCharging = f.charging;
    lastSafe = safeFlags(f);
}

bool ChassisControl::transmitLocked(const CanCommand &cmd, qint64 now) {
    if (cmd.family == CanCommand::Disabled) return false;
    if (lastTxMs >= 0 && now - lastTxMs < 10) return true;
    int &counter = cmd.family == CanCommand::Body ? bodyCounter : steerCounter;
    counter = (counter + 1) & 15;
    const QByteArray data = encodeCanCommand(cmd, counter);
    const qint64 gap = lastTxMs >= 0 ? now - lastTxMs : 0;
    if (lastTxMs >= 0) {
        lastGapMs = double(gap);
        maxGapMs = qMax(maxGapMs, double(gap));
    }
    const bool sent = sendFrame(cmd.canId(), data);
    lastTxMs = now;
    if (sent) {
        ++txFrames;
        lastOutput = cmd;
    } else {
        ++txErrors;
    }
    return sent;
}

void ChassisControl::startStoppingLocked(const QString &reason, qint64 now) {
    if (phase == ActionStopping) {
        if (reason == "remote_override" || reason == "safety_inhibited"
            || reason == "feedback_lost")
            actionStopReason = reason;
        return;
    }
    stopBase = lastOutput.family != CanCommand::Disabled ? lastOutput : target;
    if (stopBase.family == CanCommand::Disabled) stopBase = target;
    stopBase = stopBase.zero();
    actionStopReason = reason;
    stopStartMs = now;
    stopStableSince = 0;
    stopFeedbackMissingSince = -1;
    phase = ActionStopping;
    if (reason == "remote_override") {
        // Never transmit anything when the physical remote has taken over.
        finishActionLocked("remote_override", now);
    }
}

void ChassisControl::finishActionLocked(const QString &reason, qint64 now) {
    Q_UNUSED(now)
    reasonText = reason;
    phase = Idle;
    target = CanCommand();
    lastOutput = CanCommand();
    stopBase = CanCommand();
    if (actionDetached) {
        actionId.clear();
        actionName.clear();
        actionStopReason.clear();
        actionLastReason.clear();
        actionDone = false;
        actionDetached = false;
    } else {
        actionDone = true;
        actionLastReason = reason;
        actionStopReason.clear();
    }
}

void ChassisControl::finishJobLocked(bool okResult, const QString &reason) {
    lastJobResult = Json{{"ok", okResult}, {"job", jobName}, {"reason", reason}};
    reasonText = reason;
    phase = Idle;
    jobName.clear();
    jobStep = 0;
    jobTarget = CanCommand();
    rawData.clear();
    lastOutput = CanCommand();
}

Json ChassisControl::startAction(const QString &actionId, const QString &name,
                                 const Json &args, int durationMsIn, qint64 now) {
    QMutexLocker lock(&mutex);
    if (!txEnabled) return fail("NOT_ENABLED");
    if (phase != Idle || !this->actionId.isEmpty()) return fail("BUSY");
    CanCommand cmd;
    QString errorCode;
    const Json parsed = parseCommand(name, args, cmd, errorCode);
    if (!parsed.value("ok").toBool()) return parsed;
    const Feedback f = feedbackFrom(readState(now));
    updatePublicLocked(f);
    if (!f.allOk) return fail("STALE_FEEDBACK");
    if (f.remote) return fail("REMOTE_OVERRIDE");
    if (f.estop || f.bumper || f.charging) return fail("SAFETY_INHIBITED");
    if (!f.stopped) return fail("NOT_STOPPED");
    if (cmd.family == CanCommand::Body && cmd.gear == 6
        && cmd.wz == 0.0 && !alignedStraight(f)) {
        return fail("WHEELS_NOT_ALIGNED");
    }
    this->actionId = actionId;
    actionName = name;
    target = cmd;
    durationMs = durationMsIn;
    actionStartMs = now;
    leaseDeadline = now + LeaseMs;
    actionDone = false;
    actionDetached = false;
    actionStopReason.clear();
    actionLastReason.clear();
    prepareSince = 0;
    stopStableSince = 0;
    stopFeedbackMissingSince = -1;
    crabConfirmed = false;
    lastOutput = cmd.zero();
    reasonText = "started";
    phase = ActionPrepare;
    qInfo() << "motion started" << name << "gear" << cmd.gear;
    return ok({{"accepted", true}, {"action_id", actionId}, {"state", phaseName(phase)}});
}

bool ChassisControl::keepaliveAction(const QString &actionIdIn, qint64 now) {
    QMutexLocker lock(&mutex);
    if (!txEnabled || actionIdIn.isEmpty() || actionIdIn != actionId || actionDone
        || phase == Idle || phase == ActionStopping)
        return false;
    leaseDeadline = now + LeaseMs;
    return true;
}

Json ChassisControl::updateAction(const QString &actionIdIn, const Json &args, qint64 now) {
    QMutexLocker lock(&mutex);
    if (actionIdIn.isEmpty() || actionIdIn != actionId || actionDone)
        return fail("NO_CONTROL");
    if (phase != ActionRun) return fail("BUSY");
    CanCommand cmd;
    QString errorCode;
    const Json parsed = parseCommand(actionName, args, cmd, errorCode);
    if (!parsed.value("ok").toBool()) return parsed;
    if (cmd.family != target.family || cmd.gear != target.gear)
        return fail("INVALID_PARAM");
    if (cmd.family == CanCommand::Steer
        && std::abs(cmd.angle - target.angle) > 1e-6)
        return fail("INVALID_PARAM");
    if (cmd.family == CanCommand::Body && cmd.gear == 8) {
        const double a = crabDirection(target.vx, target.vy);
        const double b = crabDirection(cmd.vx, cmd.vy);
        double diff = std::fmod(std::abs(a - b), 180.0);
        if (diff > 90.0) diff = 180.0 - diff;
        if (diff > 1.0) return fail("INVALID_PARAM");
    }
    const Feedback f = feedbackFrom(readState(now));
    updatePublicLocked(f);
    if (!f.allOk) return fail("STALE_FEEDBACK");
    if (!holdingTarget(f, cmd)) return fail("WHEELS_NOT_ALIGNED");
    target = cmd;
    reasonText = "updated";
    return ok({{"step", 1}});
}

Json ChassisControl::requestStopAction(const QString &actionIdIn, const QString &reason,
                                       qint64 now) {
    QMutexLocker lock(&mutex);
    if (actionIdIn.isEmpty() || actionIdIn != actionId) return fail("NO_CONTROL");
    if (actionDone || phase == Idle) return ok({{"step", 1}});
    if (phase == ActionPrepare || phase == ActionRun) startStoppingLocked(reason, now);
    else if (phase == ActionStopping && !reason.isEmpty() && reason != "completed"
             && reason != "expired")
        actionStopReason = reason;
    return ok({{"step", 1}});
}

void ChassisControl::abortAction(const QString &actionIdIn, const QString &reason, qint64 now) {
    QMutexLocker lock(&mutex);
    if (actionIdIn.isEmpty() || actionIdIn != actionId) return;
    if (phase == ActionPrepare || phase == ActionRun) {
        actionDetached = true;
        startStoppingLocked(reason, now);
    } else if (phase == ActionStopping) {
        actionDetached = true;
    } else {
        actionId.clear();
        actionName.clear();
        actionDone = false;
        actionLastReason.clear();
        actionStopReason.clear();
        actionDetached = false;
    }
}

QString ChassisControl::doneReason(const QString &actionIdIn) const {
    QMutexLocker lock(&mutex);
    if (!actionIdIn.isEmpty() && actionIdIn == actionId && actionDone)
        return actionLastReason;
    return {};
}

void ChassisControl::clearAction(const QString &actionIdIn) {
    QMutexLocker lock(&mutex);
    if (actionIdIn.isEmpty() || actionIdIn != actionId) return;
    if (phase != Idle && !actionDone) return;
    actionId.clear();
    actionName.clear();
    actionDone = false;
    actionLastReason.clear();
    actionStopReason.clear();
    actionDetached = false;
    lastOutput = CanCommand();
}

static QString safetyReject(const ChassisControl::Feedback &f) {
    if (!f.errorEmpty) return "STALE_FEEDBACK";
    if (f.remote) return "REMOTE_OVERRIDE";
    if (f.estop || f.bumper || f.charging) return "SAFETY_INHIBITED";
    return {};
}

Json ChassisControl::unlock(qint64 now) {
    QMutexLocker lock(&mutex);
    if (!txEnabled) return fail("NOT_ENABLED");
    if (phase != Idle || !actionId.isEmpty() || !jobName.isEmpty()) return fail("BUSY");
    const Feedback f = feedbackFrom(readState(now));
    updatePublicLocked(f);
    if (!f.allOk) return fail("STALE_FEEDBACK");
    const QString reject = safetyReject(f);
    if (!reject.isEmpty()) return fail(reject);
    if (!resting(f)) return fail("NOT_STOPPED");
    phase = JobUnlock;
    jobName = "unlock";
    jobStep = 0;
    jobStartMs = now;
    stopStableSince = 0;
    reasonText = "unlocking";
    return ok({{"accepted", true}, {"job", "unlock"}});
}

Json ChassisControl::park(qint64 now) {
    QMutexLocker lock(&mutex);
    if (!txEnabled) return fail("NOT_ENABLED");
    if (phase != Idle || !actionId.isEmpty() || !jobName.isEmpty()) return fail("BUSY");
    const Feedback f = feedbackFrom(readState(now));
    updatePublicLocked(f);
    if (!f.allOk) return fail("STALE_FEEDBACK");
    const QString reject = safetyReject(f);
    if (!reject.isEmpty()) return fail(reject);
    if (!resting(f)) return fail("NOT_STOPPED");
    phase = JobPark;
    jobName = "park";
    jobStartMs = now;
    jobTarget = bodyCommand(1);
    stopStableSince = 0;
    reasonText = "parking";
    return ok({{"accepted", true}, {"job", "park"}});
}

Json ChassisControl::preSteer(const QString &gear, double angleDeg, qint64 now) {
    QMutexLocker lock(&mutex);
    if (!txEnabled) return fail("NOT_ENABLED");
    if (phase != Idle || !actionId.isEmpty() || !jobName.isEmpty()) return fail("BUSY");
    if ((gear != "4t4d" && gear != "crab") || std::abs(angleDeg) > 90.0001
        || !std::isfinite(angleDeg))
        return fail("INVALID_PARAM");
    const Feedback f = feedbackFrom(readState(now));
    updatePublicLocked(f);
    if (!f.allOk) return fail("STALE_FEEDBACK");
    const QString reject = safetyReject(f);
    if (!reject.isEmpty()) return fail(reject);
    if (!resting(f)) return fail("NOT_STOPPED");
    phase = JobPreSteer;
    jobName = "pre_steer";
    jobStartMs = now;
    jobTarget = steerCommand(gear == "4t4d" ? 5 : 7, 0, angleDeg);
    stopStableSince = 0;
    reasonText = "pre_steering";
    return ok({{"accepted", true}, {"job", "pre_steer"}});
}

Json ChassisControl::stop(qint64 now) {
    QMutexLocker lock(&mutex);
    if (!txEnabled) return fail("NOT_ENABLED");
    if (phase == Idle) return ok({{"accepted", false}, {"state", "idle"}});
    if (phase == ActionPrepare || phase == ActionRun) {
        startStoppingLocked("stopped", now);
        return ok({{"accepted", true}, {"state", "stopping"}});
    }
    if (phase == ActionStopping) {
        actionStopReason = "stopped";
        return ok({{"accepted", true}, {"state", "stopping"}});
    }
    finishJobLocked(false, "stopped");
    reasonText = "stopped";
    return ok({{"accepted", true}, {"state", "stopped"}});
}

Json ChassisControl::rawCan(quint32 canId, const QByteArray &data, qint64 now) {
    QMutexLocker lock(&mutex);
    if (!txEnabled) return fail("NOT_ENABLED");
    if (!rawTxEnabled) return fail("RAW_DISABLED");
    if (canId != BodyCanId && canId != SteerCanId && canId != IoCanId)
        return fail("RAW_ID_NOT_ALLOWED");
    if (data.size() != 8) return fail("INVALID_PARAM");
    if (phase != Idle || !actionId.isEmpty() || !jobName.isEmpty()) return fail("BUSY");
    const Feedback f = feedbackFrom(readState(now));
    updatePublicLocked(f);
    if (!f.allOk) return fail("STALE_FEEDBACK");
    const QString reject = safetyReject(f);
    if (!reject.isEmpty()) return fail(reject);
    if (!resting(f)) return fail("NOT_STOPPED");
    phase = JobRaw;
    jobName = "raw_can";
    jobStartMs = now;
    rawId = canId;
    rawData = data;
    reasonText = "raw_sending";
    return ok({{"accepted", true}, {"job", "raw_can"}});
}

Json ChassisControl::state(qint64 now) const {
    QMutexLocker lock(&mutex);
    QString job = jobName;
    return Json{
        {"enabled", txEnabled},
        {"raw_enabled", rawTxEnabled},
        {"state", phaseName(phase)},
        {"reason", reasonText},
        {"action_id", actionId},
        {"action", actionName},
        {"action_done", actionDone},
        {"action_reason", actionLastReason},
        {"job", job},
        {"lease_ms", actionId.isEmpty() ? 0.0 : double(qMax<qint64>(0, leaseDeadline - now))},
        {"feedback_ok", lastAllOk},
        {"safe", lastSafe},
        {"stopped", lastStopped},
        {"remote", lastRemote},
        {"estop", lastEstop},
        {"bumper", lastBumper},
        {"charging", lastCharging},
        {"target", commandJson(target)},
        {"output", commandJson(lastOutput)},
        {"tx", Json{{"frames", double(txFrames)}, {"errors", double(txErrors)},
                    {"last_gap_ms", lastGapMs}, {"max_gap_ms", maxGapMs}}},
        {"counters", Json{{"body", bodyCounter}, {"steer", steerCounter}, {"io", ioCounter}}},
        {"last_job", lastJobResult}
    };
}

void ChassisControl::step(qint64 now) {
    QMutexLocker lock(&mutex);
    const Feedback f = feedbackFrom(readState(now));
    updatePublicLocked(f);

    if (phase == Idle) return;

    if (phase == ActionPrepare || phase == ActionRun || phase == ActionStopping) {
        if (f.remote) {
            finishActionLocked("remote_override", now);
            return;
        }
    }

    if (phase == ActionPrepare) {
        if (!f.allOk) { finishActionLocked("feedback_lost", now); return; }
        if (f.estop || f.bumper || f.charging) { finishActionLocked("safety_inhibited", now); return; }
        if (now > leaseDeadline) { finishActionLocked("expired", now); return; }
        if (durationMs > 0 && now >= actionStartMs + durationMs) {
            finishActionLocked("completed", now);
            return;
        }
        if (now - actionStartMs > PrepareTimeoutMs) {
            finishActionLocked("prepare_timeout", now);
            return;
        }
        if (!transmitLocked(target.zero(), now)) { finishActionLocked("tx_failed", now); return; }
        if (preparedFor(f, target)) {
            if (!prepareSince) prepareSince = now;
            else if (now - prepareSince >= 200) {
                phase = ActionRun;
                runStartMs = now;
                prepareSince = 0;
                crabConfirmed = false;
                reasonText = "running";
            }
        } else {
            prepareSince = 0;
        }
        return;
    }

    if (phase == ActionRun) {
        if (!f.allOk) {
            if (f.bodyOk && f.ioOk) startStoppingLocked("feedback_lost", now);
            else finishActionLocked("feedback_lost", now);
            return;
        }
        if (f.estop || f.bumper || f.charging) { startStoppingLocked("safety_inhibited", now); return; }
        const bool crab = target.family == CanCommand::Body && target.gear == 8;
        if (crab && !crabConfirmed) {
            if (alignedCrab(f, crabDirection(target.vx, target.vy))) {
                if (!prepareSince) prepareSince = now;
                else if (now - prepareSince >= 200) crabConfirmed = true;
            } else {
                prepareSince = 0;
            }
            if (!crabConfirmed && now - runStartMs > 3000) {
                startStoppingLocked("motion_deviation", now);
                return;
            }
        } else if (!holdingTarget(f, target)) {
            startStoppingLocked("motion_deviation", now);
            return;
        }
        if (now > leaseDeadline) { startStoppingLocked("expired", now); return; }
        if (durationMs > 0 && now >= actionStartMs + durationMs) {
            startStoppingLocked("completed", now);
            return;
        }
        const double t = rampMs > 0 ? double(now - runStartMs) / double(rampMs) : 1.0;
        const double scale = smoothStep(t);
        CanCommand out = target;
        if (out.family == CanCommand::Body) {
            out.vx *= scale;
            out.vy *= scale;
            out.wz *= scale;
            if (out.gear == 8 && out.vx == 0.0 && out.vy == 0.0) return;
        } else if (out.family == CanCommand::Steer) {
            out.speed *= scale;
        }
        if (!transmitLocked(out, now)) { finishActionLocked("tx_failed", now); return; }
        return;
    }

    if (phase == ActionStopping) {
        if (!f.bodyOk || !f.ioOk) {
            if (stopFeedbackMissingSince < 0) stopFeedbackMissingSince = now;
            if (now - stopFeedbackMissingSince > 200) { finishActionLocked("feedback_lost", now); return; }
            return;
        }
        stopFeedbackMissingSince = -1;
        if (now - stopStartMs > StopTimeoutMs) { finishActionLocked("stop_timeout", now); return; }
        const double t = rampMs > 0 ? double(now - stopStartMs) / double(rampMs) : 1.0;
        const double scale = 1.0 - smoothStep(t);
        if (lastTxMs >= 0 && now - lastTxMs < 10) return;
        CanCommand out = stopBase;
        if (scale <= 0.0) {
            out = stopBase.zero();
        } else if (out.family == CanCommand::Body) {
            out.vx *= scale;
            out.vy *= scale;
            out.wz *= scale;
        } else if (out.family == CanCommand::Steer) {
            out.speed *= scale;
        }
        if (!transmitLocked(out, now)) { finishActionLocked("tx_failed", now); return; }
        if (t < 1.0) return;
        if (f.stopped) {
            if (!stopStableSince) stopStableSince = now;
            else if (now - stopStableSince >= 200) {
                finishActionLocked(actionStopReason.isEmpty() ? "stopped" : actionStopReason, now);
            }
        } else {
            stopStableSince = 0;
        }
        return;
    }

    if (phase == JobUnlock) {
        if (f.remote) { finishJobLocked(false, "remote_override"); return; }
        if (!f.allOk) { finishJobLocked(false, "stale_feedback"); return; }
        if (f.estop || f.bumper || f.charging) { finishJobLocked(false, "safety_inhibited"); return; }
        if (!resting(f)) { finishJobLocked(false, "not_stopped"); return; }
        if (now - jobStartMs > 1000) { finishJobLocked(false, "unlock_timeout"); return; }
        if (jobStep < 4) {
            const qint64 due = jobStartMs + jobStep * 20;
            if (now >= due) {
                const bool edge = jobStep < 2;
                const int byte0 = (f.lightsMode ? 1 : 0) | (edge ? 2 : 0) | (f.lowPower ? 4 : 0);
                const int byte1 = (f.headlight ? 1 : 0) | ((f.turnLight & 3) << 2)
                                  | (f.brakeLight ? 16 : 0);
                const qint64 gap = lastTxMs >= 0 ? now - lastTxMs : 0;
                if (lastTxMs >= 0) {
                    lastGapMs = double(gap);
                    maxGapMs = qMax(maxGapMs, double(gap));
                }
                ioCounter = (ioCounter + 1) & 15;
                const QByteArray data = encodeIoCommand(byte0, byte1, f.lowRatio, ioCounter);
                const bool sent = sendFrame(IoCanId, data);
                lastTxMs = now;
                if (sent) ++txFrames;
                else {
                    ++txErrors;
                    finishJobLocked(false, "tx_failed");
                    return;
                }
                ++jobStep;
            }
        } else if (now >= jobStartMs + 4 * 20 + 20) {
            finishJobLocked(true, "unlock_sequence_sent");
        }
        return;
    }

    if (phase == JobPark || phase == JobPreSteer || phase == JobRaw) {
        if (f.remote) { finishJobLocked(false, "remote_override"); return; }
        if (!f.allOk) { finishJobLocked(false, "stale_feedback"); return; }
        if (f.estop || f.bumper || f.charging) { finishJobLocked(false, "safety_inhibited"); return; }
        if (!resting(f)) { finishJobLocked(false, "not_stopped"); return; }
        if (phase == JobPark) {
            if (now - jobStartMs > 3000) { finishJobLocked(false, "park_timeout"); return; }
            if (!transmitLocked(jobTarget, now)) { finishJobLocked(false, "tx_failed"); return; }
            if (f.stopped && f.bodyGear == 1) {
                if (!stopStableSince) stopStableSince = now;
                else if (now - stopStableSince >= 200) finishJobLocked(true, "parked");
            } else stopStableSince = 0;
            return;
        }
        if (phase == JobPreSteer) {
            if (now - jobStartMs > 3000) { finishJobLocked(false, "pre_steer_timeout"); return; }
            if (!transmitLocked(jobTarget.zero(), now)) { finishJobLocked(false, "tx_failed"); return; }
            if (alignedSteer(f, jobTarget)) {
                if (!stopStableSince) stopStableSince = now;
                else if (now - stopStableSince >= 200) finishJobLocked(true, "pre_steer_aligned");
            } else stopStableSince = 0;
            return;
        }
        if (phase == JobRaw) {
            if (now - jobStartMs > 1000) { finishJobLocked(false, "raw_timeout"); return; }
            if (lastTxMs >= 0 && now - lastTxMs < 10) return;
            const qint64 gap = lastTxMs >= 0 ? now - lastTxMs : 0;
            if (lastTxMs >= 0) {
                lastGapMs = double(gap);
                maxGapMs = qMax(maxGapMs, double(gap));
            }
            const bool sent = sendFrame(rawId, rawData);
            lastTxMs = now;
            if (sent) {
                ++txFrames;
                finishJobLocked(true, "raw_sent");
            } else {
                ++txErrors;
                finishJobLocked(false, "tx_failed");
            }
            return;
        }
    }
}
