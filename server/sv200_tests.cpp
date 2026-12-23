#include "service.h"
#include <cmath>
#include <cstdio>

static int failures = 0;

#define CHECK(condition) do { \
    if (!(condition)) { \
        std::fprintf(stderr, "FAIL line %d: %s\n", __LINE__, #condition); \
        ++failures; \
    } \
} while (0)

static void feedFrames(Sv200 &sv, const QByteArray &stream, qint64 startMs) {
    for (int offset = 0, n = 0; offset < stream.size(); offset += 8, ++n) {
        const QByteArray chunk = stream.mid(offset, 8);
        sv.feed(chunk, startMs + n * 5);
    }
}

int main() {
    // Fixed Vectors captured read-only from can1 (SV200 standard frame 0x123 at 500 kbit/s).
    const QByteArray rmc = QByteArray::fromHex(
        "24474e524d432c3133303331382e3030302c562c2c2c2c2c2c2c3038303138302c2c2c4e"
        "2c562a3230"); // $GNRMC,130318.000,V,,,,,,,080180,,,N,V*20
    const QByteArray packet = QByteArray::fromHex(
        "aacc48430e0101120000f0d9190d0000000000000000000000000000b0d40a4100000000"
        "000000000000000000000000000000000000000000000000000000000000000000000000"
        "000000000000000000000000000000000000000000000000000000000000000000000000"
        "000000000000000000000000000000000000000000000000000000000000000000000000"
        "00000000000000000000000000000100000012000000000000000200713d0abd85ebd1bc"
        "3d0a573c28880ebc0b5e9cbc84157f3f0000000000000000000000000000000000000000"
        "000000000000000000000000000000000000000000000000000000000000000000000000"
        "000000000000000000000000000000000000000000000000000000000000000000000000"
        "0000000013e8d54b");

    Sv200 sv;
    feedFrames(sv, rmc, 0);
    auto state = sv.state(100);
    CHECK(state.value("rmc").toObject().value("type").toString() == "RMC");
    CHECK(state.value("rmc").toObject().value("header").toString() == "GNRMC");
    CHECK(state.value("rmc").toObject().value("status").toString() == "V");
    CHECK(state.value("rmc").toObject().value("status_text").toString() == "无效");
    CHECK(state.value("rmc").toObject().value("lat").isNull());
    CHECK(state.value("rmc").toObject().value("checksum").toString() == "xor");
    CHECK(state.value("valid").toBool());
    CHECK(state.value("stats").toObject().value("RMC").toInt() == 1);

    feedFrames(sv, packet, 1000);
    state = sv.state(1500);
    const auto ins = state.value("ins").toObject();
    CHECK(ins.value("type").toString() == "INSPVATZCB");
    CHECK(ins.value("msg_id").toInt() == 4609);
    CHECK(ins.value("payload_bytes").toInt() == 270);
    CHECK(ins.value("status").toInt() == 0);
    CHECK(ins.value("ns").toInt() == 1);
    CHECK(ins.value("ins_mode").toInt() == 0);
    CHECK(ins.value("gnss_mode").toInt() == 0);
    CHECK(ins.value("ins_mode_text").toString() == "初始化");
    CHECK(ins.value("gnss_mode_text").toString() == "不定位不定向");
    CHECK(ins.value("has_nav").toBool() == false);
    CHECK(ins.value("checksum").toString() == "frame/init0-xor0");
    CHECK(std::abs(ins.value("acc_z").toDouble() - 0.996422) < 1e-5);
    CHECK(ins.value("valid").toBool());
    CHECK(ins.value("age_ms").toInt() == 320);
    CHECK(state.value("stats").toObject().value("INSPVATZCB").toInt() == 1);
    CHECK(state.value("stats").toObject().value("frames").toInt() == 43);

    // Expiry: still parseable data, but marked stale after the 2 s validity window.
    state = sv.state(3600);
    CHECK(state.value("valid").toBool() == false);
    CHECK(state.value("ins").toObject().value("valid").toBool() == false);
    CHECK(state.value("ins").toObject().value("age_ms").toInt() == 2420);

    // Bad CRC must not replace the last valid packet.
    QByteArray bad = packet;
    bad[30] = char(bad.at(30) ^ 0x01);
    feedFrames(sv, bad, 4000);
    state = sv.state(4300);
    CHECK(state.value("stats").toObject().value("bad_crc").toInt() >= 1);
    CHECK(state.value("invalid").toInt() >= 1);
    CHECK(std::abs(state.value("ins").toObject().value("acc_z").toDouble() - 0.996422) < 1e-5);

    // Navigation-mode labels for combined navigation + RTK float, plus GGA quality labels.
    auto asciiStream = [](const QByteArray &body) {
        quint8 x = 0;
        for (char ch : body) x ^= quint8(ch);
        return "$" + body + "*"
               + QByteArray::number(x, 16).rightJustified(2, '0') + "\r\n";
    };
    Sv200 modes;
    feedFrames(modes, asciiStream("OPTIINSPVAXA,82,2450,123.0,31.1,114.1,50,0,0,0,0,0,90,12,10,1.5"), 0);
    feedFrames(modes, asciiStream("GNGGA,123519,4807.038,N,01131.000,E,4,08,0.9,545.4,M,46.9,M,,"), 500);
    state = modes.state(700);
    const auto navx = state.value("inspvaxa").toObject();
    CHECK(navx.value("status").toInt() == 82);
    CHECK(navx.value("ins_mode").toInt() == 2);
    CHECK(navx.value("gnss_mode").toInt() == 5);
    CHECK(navx.value("ins_mode_text").toString() == "组合导航");
    CHECK(navx.value("gnss_mode_text").toString() == "RTK浮点解");
    CHECK(navx.value("has_nav").toBool());
    CHECK(state.value("gga").toObject().value("quality").toInt() == 4);
    CHECK(state.value("gga").toObject().value("quality_text").toString() == "RTK固定解");

    // Gap reset: stale partial ASCII is dropped when the stream resumes after > 500 ms.
    Sv200 gap;
    gap.feed("$GNRMC,00", 0);
    gap.feed("012", 1000);
    state = gap.state(1100);
    CHECK(state.value("stats").toObject().value("gap_reset").toInt() == 1);

    if (failures) {
        std::fprintf(stderr, "%d check(s) failed\n", failures);
        return 1;
    }
    std::printf("sv200_tests: fixed ASCII/binary vectors, mode labels, CRC, expiry and gap reset passed\n");
    return 0;
}
