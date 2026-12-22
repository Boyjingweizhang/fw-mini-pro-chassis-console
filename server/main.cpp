#include "service.h"

int main(int argc, char **argv) {
    QCoreApplication app(argc, argv);
    QCommandLineParser cli;
    cli.addHelpOption();
    cli.addOption({"bind", "Listen IP", "ip", "127.0.0.1"});
    cli.addOption({"port", "TCP port", "port", "9527"});
    cli.addOption({"can", "Optional read-only SocketCAN interface", "name"});
    cli.process(app);
    QHostAddress host(cli.value("bind"));
    const int port = cli.value("port").toInt();
    if (host.isNull() || port < 1 || port > 65535) cli.showHelp(2);

    Service service;
    QTimer canTimer;
    if (cli.isSet("can")) {
        service.chassis.openBus(cli.value("can"));
        if (service.chassis.fd < 0) qWarning() << service.chassis.error;
        QObject::connect(&canTimer, &QTimer::timeout, [&] {
            service.chassis.poll(service.clock.elapsed());
        });
        canTimer.start(5);
    }
    QTcpServer server;
    QObject::connect(&server, &QTcpServer::newConnection, [&] {
        while (auto *peer = server.nextPendingConnection()) {
            if (server.findChildren<QTcpSocket*>().size() > 16) {
                peer->abort();
                peer->deleteLater();
            } else new Session(service, peer);
        }
    });
    if (!server.listen(host, quint16(port))) {
        qCritical() << server.errorString();
        return 1;
    }
    qInfo() << "vehicle_server 0.2 | monitor only |" << host << port;
    return app.exec();
}
