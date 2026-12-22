#pragma once
#include <QtCore>
#include <QtNetwork>
#include <functional>
#include <memory>
using Json = QJsonObject;
using Array = QJsonArray;

struct Chassis {
    QString channel, error;
    int fd = -1;
    quint64 received = 0, invalid = 0;
    quint64 transmitted = 0, txErrors = 0;
    mutable QMutex mutex;
    QMutex txMutex;
    QMap<QString, QPair<qint64, Json>> samples;
    void openBus(const QString &name);
    void poll(qint64 now);
    void ingestFrame(quint32 canId, const QByteArray &data, qint64 now);
    bool sendFrame(quint32 canId, const QByteArray &data);
    Json state(qint64 now) const;
    ~Chassis();
private:
    void ingestFrameLocked(quint32 canId, const QByteArray &data, qint64 now);
};

struct Sv200 {
    struct Event { qint64 at = 0; Json data; };
    struct GsvGroup {
        QMap<int, Array> pages;
        int parts = 0, visible = 0;
    };
    QString channel, error;
    int fd = -1;
    quint64 received = 0, invalid = 0;
    qint64 lastFeedMs = -1, lastValidMs = -1;
    QByteArray input;
    QMap<QString, Event> latest;
    QMap<QString, quint64> counters;
    QMap<QString, GsvGroup> gsvGroups;
    void openBus(const QString &name);
    void poll(qint64 now);
    void feed(const QByteArray &data, qint64 now);
    Json state(qint64 now) const;
    QString summary(qint64 now) const;
    ~Sv200();
};

class Session;
struct Command {
    Json description;
    std::function<Json(Session &, const Json &)> run;
};
struct Topic {
    int maxHz = 0;
    std::function<Json()> snapshot;
};
class ChassisControl;
struct Service {
    QElapsedTimer clock;
    Chassis chassis;
    Sv200 sv200;
    std::unique_ptr<ChassisControl> motion;
    bool chassisTxEnabled = false, allowRawCan = false;
    QMap<QString,Command> commands;
    QMap<QString,Topic> topics;
    QMap<QString,Json> parameters;
    QString demoOwner;
    double value = 0, scale = 1;
    Service(bool enableChassisTx = false, bool enableRawCan = false);
    ~Service();
    Json status() const;
    void add(QString name, QString title, Array fields,
             std::function<Json(Session &, const Json &)> run);
};

struct Session : QObject {
    Service &service;
    QTcpSocket *socket;
    QByteArray input;
    struct Subscription { int ms; qint64 next; };
    QMap<QString,Subscription> subscriptions;
    quint32 serial = 0;
    QTimer timer;
    QString action;
    Array steps;
    int index = 0;
    qint64 deadline = 0, expires = 0, lastRead = 0;
    bool chassisAction = false;
    bool stopPending = false;
    QString stopReason;
    Session(Service &, QTcpSocket *);
    void read();
    void send(int type, quint32 seq, const Json &msg);
    void tick();
    void finish(const QString &reason);
    void startStep();
    Json execute(const Json &request);
    Json control(QString cmd, const Json &params);
};
inline Json fail(QString code) { return {{"ok",false},{"error",code}}; }
inline Json ok(Json data = {}) { return {{"ok",true},{"data",data}}; }
inline bool between(QJsonValue v, double low, double high) {
    return v.isDouble() && v.toDouble() >= low && v.toDouble() <= high;
}
