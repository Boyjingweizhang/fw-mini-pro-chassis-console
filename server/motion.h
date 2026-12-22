#pragma once
#include "service.h"
#include "chassis_codec.h"
#include <atomic>

class ChassisControl : public QThread {
public:
    using StateFn = std::function<Json(qint64)>;
    using SendFn = std::function<bool(quint32, const QByteArray &)>;

    ChassisControl(StateFn readState, SendFn sendFrame, const QElapsedTimer &clock,
                   bool enableTx, bool enableRaw);
    ~ChassisControl() override;

    // Continuous/timed chassis actions (used by Session START/KEEPALIVE/UPDATE/STOP/RELEASE).
    Json startAction(const QString &actionId, const QString &name, const Json &args,
                     int durationMs, qint64 now);
    bool keepaliveAction(const QString &actionId, qint64 now);
    Json updateAction(const QString &actionId, const Json &args, qint64 now);
    Json requestStopAction(const QString &actionId, const QString &reason, qint64 now);
    void abortAction(const QString &actionId, const QString &reason, qint64 now);
    QString doneReason(const QString &actionId) const;
    void clearAction(const QString &actionId);

    // One-shot chassis commands.
    Json unlock(qint64 now);
    Json park(qint64 now);
    Json preSteer(const QString &gear, double angleDeg, qint64 now);
    Json stop(qint64 now);
    Json rawCan(quint32 canId, const QByteArray &data, qint64 now);

    Json state(qint64 now) const;
    bool enabled() const { return txEnabled; }
    bool rawEnabled() const { return rawTxEnabled; }

    // Exposed for fixed-vector unit tests; called by worker thread in normal operation.
    void step(qint64 now);

protected:
    void run() override;

private:
    enum Phase { Idle, ActionPrepare, ActionRun, ActionStopping, JobUnlock, JobPark, JobPreSteer, JobRaw };

public:
    struct Feedback {
        bool bound = false, errorEmpty = true, bodyOk = false, ioOk = false;
        bool wheelsOk = false, anglesOk = false, allOk = false, stopped = false;
        bool remote = false, estop = false, bumper = false, charging = false;
        int bodyGear = 0, steerGear = 0;
        double vx = 0, vy = 0, wz = 0, steerAngle = 0;
        double frontLeft = 0, frontRight = 0, rearLeft = 0, rearRight = 0;
        double wheelSpeed[4] = {0, 0, 0, 0};
        bool lightsMode = false, lowPower = false, headlight = false, brakeLight = false;
        int turnLight = 0, lowRatio = 0;
    };

private:
    static Json parseCommand(const QString &name, const Json &args, CanCommand &out,
                             QString &errorCode);
    static Feedback feedbackFrom(const Json &state);
    static bool safeFlags(const Feedback &f);
    static bool resting(const Feedback &f);
    static bool alignedStraight(const Feedback &f);
    static bool alignedCrab(const Feedback &f, double angleDeg);
    static bool alignedSteer(const Feedback &f, const CanCommand &cmd);
    static bool gearMatches(const Feedback &f, const CanCommand &cmd);
    static bool preparedFor(const Feedback &f, const CanCommand &cmd);
    static bool holdingTarget(const Feedback &f, const CanCommand &cmd);
    static double crabDirection(double vx, double vy);
    static QString phaseName(Phase phase);
    static Json commandJson(const CanCommand &cmd);
    static double smoothStep(double t);

    void startStoppingLocked(const QString &reason, qint64 now);
    void finishActionLocked(const QString &reason, qint64 now);
    void finishJobLocked(bool ok, const QString &reason);
    bool transmitLocked(const CanCommand &cmd, qint64 now);
    void updatePublicLocked(const Feedback &f);
    void tickLocked(qint64 now);

    StateFn readState;
    SendFn sendFrame;
    const QElapsedTimer &clock;
    bool txEnabled, rawTxEnabled;
    mutable QMutex mutex;
    std::atomic<bool> quitFlag{false};

    Phase phase = Idle;
    QString reasonText;
    QString actionId, actionName, actionStopReason, actionLastReason;
    bool actionDone = false, actionDetached = false;
    CanCommand target, stopBase, lastOutput;
    int durationMs = 0, rampMs = 500;
    qint64 actionStartMs = 0, runStartMs = 0, leaseDeadline = 0, stopStartMs = 0;
    qint64 prepareSince = 0, stopStableSince = 0;
    bool crabConfirmed = false;

    QString jobName;
    int jobStep = 0;
    qint64 jobStartMs = 0;
    CanCommand jobTarget;
    quint32 rawId = 0;
    QByteArray rawData;
    Json lastJobResult;
    Json lastFeedback;

    bool lastSafe = false, lastAllOk = false, lastStopped = false;
    bool lastRemote = false, lastEstop = false, lastBumper = false, lastCharging = false;
    int bodyCounter = 0, steerCounter = 0, ioCounter = 0;
    quint64 txFrames = 0, txErrors = 0;
    qint64 lastTxMs = -1;
    double lastGapMs = 0, maxGapMs = 0;
    qint64 stopFeedbackMissingSince = -1;
};
