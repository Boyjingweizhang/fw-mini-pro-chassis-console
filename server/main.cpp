#include "service.h"
#include "motion.h"
#include <cstdio>

static QFile logFile;
static QMutex logMutex;

static void messageHandler(QtMsgType type, const QMessageLogContext &, const QString &msg) {
    const char *level = "INFO";
    if (type == QtDebugMsg) level = "DEBUG";
    else if (type == QtWarningMsg) level = "WARN";
    else if (type == QtCriticalMsg) level = "CRITICAL";
    else if (type == QtFatalMsg) level = "FATAL";
    const QByteArray line = (QDateTime::currentDateTime().toString(Qt::ISODateWithMs)
                             + " [" + level + "] " + msg + "\n").toLocal8Bit();
    QMutexLocker lock(&logMutex);
    std::fwrite(line.constData(), 1, size_t(line.size()), stderr);
    std::fflush(stderr);
    if (logFile.isOpen()) {
        logFile.write(line);
        logFile.flush();
    }
}

int main(int argc, char **argv) {
    QCoreApplication app(argc, argv);
    QCoreApplication::setApplicationName("vehicle_server");
    QCoreApplication::setApplicationVersion("0.2.0");
    QCommandLineParser cli;
    cli.addHelpOption();
    cli.addVersionOption();
    cli.addOption({"config", "JSON configuration file", "file"});
    cli.addOption({"bind", "Listen IP (overrides config)", "ip", "0.0.0.0"});
    cli.addOption({"port", "TCP port (overrides config)", "port", "9527"});
    cli.addOption({"can", "Optional read-only chassis SocketCAN interface (overrides config)", "name"});
    cli.addOption({"sv200-can", "Optional read-only SV200 SocketCAN interface (overrides config)", "name"});
    cli.addOption({"chassis-tx", "Enable real chassis CAN transmit commands (default off)"});
    cli.addOption({"allow-raw-can", "Allow restricted raw CAN command frames (requires --chassis-tx)"});
    cli.addOption({"log", "Log file path, stderr is always written", "file"});
    cli.process(app);

    QJsonObject config;
    const QString configPath = cli.value("config");
    if (!configPath.isEmpty()) {
        QFile file(configPath);
        if (!file.open(QIODevice::ReadOnly)) {
            qCritical().noquote() << "cannot open config" << configPath << ":" << file.errorString();
            return 2;
        }
        QJsonParseError error{};
        const auto doc = QJsonDocument::fromJson(file.readAll(), &error);
        if (error.error != QJsonParseError::NoError || !doc.isObject()) {
            qCritical().noquote() << "invalid config" << configPath << ":"
                                  << (error.error == QJsonParseError::NoError ? "root must be an object"
                                                                              : error.errorString());
            return 2;
        }
        config = doc.object();
    }

    QString configError;
    QString bind = "0.0.0.0";
    int port = 9527;
    QString canInterface, sv200Interface, logPath;
    bool chassisTx = false, allowRawCan = false;
    auto readString = [&](const char *key, QString &target) {
        if (!config.contains(key)) return;
        if (!config.value(key).isString()) {
            configError = QString("config key '%1' must be a string").arg(key);
            return;
        }
        target = config.value(key).toString();
    };
    auto readBool = [&](const char *key, bool &target) {
        if (!config.contains(key)) return;
        if (!config.value(key).isBool()) {
            configError = QString("config key '%1' must be a boolean").arg(key);
            return;
        }
        target = config.value(key).toBool();
    };
    readString("bind", bind);
    readString("can", canInterface);
    readString("sv200_can", sv200Interface);
    readString("log", logPath);
    readBool("chassis_tx", chassisTx);
    readBool("allow_raw_can", allowRawCan);
    if (config.contains("port")) {
        const auto value = config.value("port");
        if (!value.isDouble() || value.toDouble() != double(int(value.toDouble()))
            || value.toInt() < 1 || value.toInt() > 65535)
            configError = "config key 'port' must be an integer in 1..65535";
        else
            port = value.toInt();
    }
    if (cli.isSet("bind")) bind = cli.value("bind");
    if (cli.isSet("port")) {
        bool ok = false;
        port = cli.value("port").toInt(&ok);
        if (!ok) configError = "invalid --port value";
    }
    if (cli.isSet("can")) canInterface = cli.value("can");
    if (cli.isSet("sv200-can")) sv200Interface = cli.value("sv200-can");
    if (cli.isSet("log")) logPath = cli.value("log");
    if (cli.isSet("chassis-tx")) chassisTx = true;
    if (cli.isSet("allow-raw-can")) allowRawCan = true;
    if (allowRawCan && !chassisTx) configError = "--allow-raw-can requires --chassis-tx";
    if (!configError.isEmpty()) {
        qCritical().noquote() << configError;
        return 2;
    }

    if (!logPath.isEmpty()) {
        logFile.setFileName(logPath);
        if (!logFile.open(QIODevice::WriteOnly | QIODevice::Append | QIODevice::Text)) {
            qCritical().noquote() << "cannot open log file" << logPath << ":" << logFile.errorString();
            return 2;
        }
    }
    qInstallMessageHandler(messageHandler);

    QHostAddress host(bind);
    if (host.isNull() || port < 1 || port > 65535) {
        qCritical().noquote() << "invalid listen address or port:" << bind << port;
        return 2;
    }

    Service service(chassisTx, allowRawCan);
    QTimer canTimer;
    if (!canInterface.isEmpty()) {
        service.chassis.openBus(canInterface);
        if (service.chassis.fd < 0)
            qWarning() << "chassis CAN open failed:" << canInterface << service.chassis.error;
    }
    if (chassisTx) {
        if (canInterface.isEmpty())
            qWarning() << "--chassis-tx requested without --can; motion commands will fail with STALE_FEEDBACK";
        service.motion->start();
    }
    if (!sv200Interface.isEmpty()) {
        service.sv200.openBus(sv200Interface);
        if (service.sv200.fd < 0)
            qWarning() << "SV200 CAN open failed:" << sv200Interface << service.sv200.error;
    }
    if (!canInterface.isEmpty() || !sv200Interface.isEmpty()) {
        QObject::connect(&canTimer, &QTimer::timeout, [&] {
            const qint64 now = service.clock.elapsed();
            service.chassis.poll(now);
            service.sv200.poll(now);
        });
        canTimer.start(5);
    }
    QTcpServer server;
    QObject::connect(&server, &QTcpServer::newConnection, [&] {
        while (auto *peer = server.nextPendingConnection()) {
            if (server.findChildren<QTcpSocket*>().size() > 16) {
                qWarning() << "too many clients, rejecting connection";
                peer->abort();
                peer->deleteLater();
            } else new Session(service, peer);
        }
    });
    if (!server.listen(host, quint16(port))) {
        qCritical() << server.errorString();
        return 1;
    }
    qInfo() << "vehicle_server" << QCoreApplication::applicationVersion()
            << "| monitor only |" << host.toString() << port
            << "| can" << (canInterface.isEmpty() ? QString("(none)") : canInterface)
            << "| sv200_can" << (sv200Interface.isEmpty() ? QString("(none)") : sv200Interface)
            << "| chassis_tx" << (chassisTx ? "ON" : "off")
            << "| raw_can" << (allowRawCan ? "ON" : "off")
            << "| config" << (configPath.isEmpty() ? QString("(none)") : configPath);
    return app.exec();
}
